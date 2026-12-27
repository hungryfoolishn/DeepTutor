"""NL → Intent → Draft pipeline (S0.2B B02/B04/B06/B07).

One structured REAL_LLM call per understanding pass + deterministic
post-processing. The deterministic layer always has the final word on:
model existence, parameter ranges/units, scientific-parameter provenance,
feasibility and budget. The deterministic reply patterns for clarification
answers (percentage vs percentage point, missing attempts) are hard-coded
so the critical cases never depend on model phrasing.
"""

from __future__ import annotations

import json
import re
from typing import Any

from deeptutor.experiments.drafts import DraftManager, DraftStatus
from deeptutor.experiments.intelligence import (
    MODEL_REGISTRY_SUMMARY,
    Ambiguity,
    AssumptionProposal,
    ExperimentIntent,
    HypothesisProposal,
    IntentType,
    ModelMatchStatus,
    ParameterSource,
    ParameterValue,
    check_feasibility,
    match_model,
)
from deeptutor.experiments.models import SYSTEM_DEFAULTS as DEFAULTS
from deeptutor.experiments.models import (
    ExperimentSpec,
    ProbabilityParameters,
    StrategySpec,
)
from deeptutor.experiments.nl_adapter import adapt_deterministic

_SYSTEM_PROMPT = (
    """你是实验设计理解助手。把用户消息结合当前实验草稿转化为结构化意图 JSON。
只输出 JSON。schema:
{
  "intent_type": "CREATE_EXPERIMENT|UPDATE_DRAFT|COMPARE_STRATEGIES|COMPARE_VERSIONS|RERUN|EXPLAIN_RESULT|REVIEW_ASSUMPTIONS|PROPOSE_HYPOTHESIS|CLARIFY|EXPORT_FINDING|UNSUPPORTED|NON_EXPERIMENT",
  "research_question": "提炼后的研究问题（中文）",
  "candidate_model": "fixed_independent_bernoulli|failure_conditioned_linear_learning|null",
  "hypothesis": "候选假设一句话（模型推测，需用户确认）",
  "parameters": {
    "initial_probability": {"value": 0-1小数, "source": "USER_EXPLICIT|CONTEXT_INHERITED|SYSTEM_DEFAULT|MODEL_PROPOSED"},
    "attempts": {"value": 非负整数, "source": "..."},
    "learning_increment": {"value": 0-1小数绝对增量, "source": "..."},
    "probability_cap": {"value": 0-1小数, "source": "..."}
  },
  "assumptions": ["模型提出的假设（每条一句）"],
  "ambiguities": [{"topic": "简短标识", "question": "向用户提出的澄清问题", "options": ["选项1","选项2"]}],
  "unsupported_reason": "intent_type=UNSUPPORTED 时的原因说明"
}
硬规则：
- 可用模型只有这两个，禁止虚构其他模型：
"""
    + MODEL_REGISTRY_SUMMARY
    + """
- '1%'=0.01；'0.1个百分点'=绝对增量0.001；'提高0.1%'（相对）=歧义，必须放入 ambiguities。
- 用户没有明确说出的 learning_increment/probability_cap，source 必须是 MODEL_PROPOSED。
- 尝试之间存在相关性、期望成功次数、资源约束/成本、现实因果问题 → intent_type=UNSUPPORTED 并说明。
- 与实验无关的普通对话 → intent_type=NON_EXPERIMENT。
- 用户只是回答了上一轮澄清问题（如"100次"、"0.1个百分点"）→ 把答案放进 parameters，
  intent_type=CLARIFY，不要当成全新问题。
- 当前草稿里已有的参数，用户未提及 → 不要输出（保持继承），或 source=CONTEXT_INHERITED。"""
)


def build_spec_from_intent(
    intent: ExperimentIntent,
    current: ExperimentSpec | None,
) -> tuple[ExperimentSpec, dict[str, Any], bool]:
    """Deterministic merge of an intent onto the current draft/none.
    Returns (spec, provenance, needs_clarification)."""

    # scientific merge: explicit values win; otherwise inherit; never invent
    merged: dict[str, Any] = {}
    provenance: dict[str, Any] = {}
    base_params = (
        current.parameters.model_dump()
        if current is not None
        else {"initial_probability": 0.01, "attempts": 100, **DEFAULTS}
    )
    for key in ("initial_probability", "attempts", "simulations", "seed"):
        if key in intent.parameters:
            merged[key] = intent.parameters[key].value
            if key in ("attempts", "simulations", "seed") and merged[key].is_integer():
                merged[key] = int(merged[key])
            provenance[key] = intent.parameters[key].source.value
        elif current is not None:
            merged[key] = base_params[key]
            provenance[key] = ParameterSource.CONTEXT_INHERITED.value
        else:
            merged[key] = base_params[key]
            # fresh draft placeholder values stay MODEL_PROPOSED: they are
            # not transparent cost defaults and require user confirmation
            provenance[key] = (
                ParameterSource.MODEL_PROPOSED.value
                if key in ("initial_probability", "attempts")
                else ParameterSource.SYSTEM_DEFAULT.value
            )

    strategies: list[dict[str, Any]] = (
        [s.model_dump() for s in current.strategies]
        if current
        else [{"id": "fixed", "learning_increment": 0.0, "probability_cap": None}]
    )
    learning = intent.parameters.get("learning_increment")
    cap = intent.parameters.get("probability_cap")
    if learning is not None:
        entry = next((s for s in strategies if s["id"] == "learning"), None)
        if entry is None:
            entry = {"id": "learning", "learning_increment": 0.0, "probability_cap": None}
            strategies.append(entry)
        entry["learning_increment"] = learning.value
        provenance["learning_increment"] = learning.source.value
        if cap is not None:
            entry["probability_cap"] = cap.value
            provenance["probability_cap"] = cap.source.value
        elif entry.get("probability_cap") in (None, 0) and current is None:
            # cap missing → scientific parameter stays unset: ask, don't inject
            entry["probability_cap"] = None
    elif cap is not None:
        entry = next((s for s in strategies if s["id"] == "learning"), None)
        if entry is not None:
            entry["probability_cap"] = cap.value
            provenance["probability_cap"] = cap.source.value

    # negation: 不考虑学习反馈 / remove learning strategy
    question_text = intent.original_question
    if re.search(r"不(考虑|要|用|需要)学习|去掉学习|不要反馈|没有学习", question_text):
        strategies = [s for s in strategies if s["id"] != "learning"]
        provenance.pop("learning_increment", None)
        provenance.pop("probability_cap", None)

    try:
        spec = ExperimentSpec(
            experiment_type="repeated_probability",
            title=(current.title if current else "低概率事件与学习反馈"),
            question=intent.research_question
            or (current.question if current else intent.original_question),
            hypothesis=(
                intent.hypothesis.statement
                if intent.hypothesis
                else (
                    current.hypothesis if current else "增加尝试次数时，至少成功一次的概率不会下降"
                )
            ),
            assumptions=(
                [a.statement for a in intent.assumptions]
                if intent.assumptions
                else (
                    current.assumptions
                    if current
                    else [
                        "固定概率模型下各次尝试独立",
                        "学习模型下概率按失败次数递增",
                        "成功后停止本轮",
                        "不考虑时间和资源成本",
                    ]
                )
            ),
            parameters=ProbabilityParameters(**merged),
            strategies=[StrategySpec(**s) for s in strategies],
        )
    except ValueError:
        # invalid merged parameters → clarification, never silent execution
        provenance.update(
            {k: ParameterSource.MODEL_PROPOSED.value for k in merged if k not in provenance}
        )
        return _draft_fallback(intent, current, provenance), provenance, True

    needs_clarification = bool(intent.ambiguities or intent.missing_parameters)
    if "attempts" not in intent.parameters and current is None:
        needs_clarification = True
    if any(
        provenance.get(k) == ParameterSource.MODEL_PROPOSED.value
        for k in ("initial_probability", "attempts")
    ):
        needs_clarification = True
    return spec, provenance, needs_clarification


def _draft_fallback(
    intent: ExperimentIntent, current: ExperimentSpec | None, provenance: dict[str, Any]
) -> ExperimentSpec:
    if current is not None:
        return current
    # Draft-stage placeholder values; they stay MODEL_PROPOSED in provenance
    # and still require explicit user confirmation before any run.
    params = {"initial_probability": 0.01, "attempts": 100, **DEFAULTS}
    for key in ("initial_probability", "attempts"):
        provenance[key] = ParameterSource.MODEL_PROPOSED.value
    return ExperimentSpec(
        experiment_type="repeated_probability",
        title="低概率事件与学习反馈",
        question=intent.original_question,
        hypothesis="待确认",
        parameters=ProbabilityParameters(**params),
        strategies=[StrategySpec(id="fixed", learning_increment=0.0)],
    )


class UnderstandingPipeline:
    """Session-scoped understanding: text (+draft) → intent → draft update."""

    def __init__(self, drafts: DraftManager, *, use_llm: bool = True, client=None) -> None:
        self._client = client
        self._drafts = drafts
        self._use_llm = use_llm

    # -- LLM call ---------------------------------------------------------

    async def _llm_intent(self, text: str, draft: dict[str, Any] | None) -> dict[str, Any]:
        from deeptutor.services.llm.client import get_llm_client

        client = self._client if self._client is not None else get_llm_client()
        user_prompt = _SYSTEM_PROMPT + "\n\n用户消息：" + text
        if draft:
            spec = draft["spec"]
            user_prompt += "\n\n当前草稿（JSON，用户未提及的参数将继承）：" + json.dumps(
                {
                    "research_question": spec.question,
                    "parameters": spec.parameters.model_dump(),
                    "strategies": [s.model_dump() for s in spec.strategies],
                },
                ensure_ascii=False,
            )
            if draft.get("pending_questions"):
                user_prompt += "\n\n上一轮向用户提出的问题：" + json.dumps(
                    draft["pending_questions"], ensure_ascii=False
                )
        from deeptutor.utils.json_parser import safe_json_loads

        raw = await client.complete(user_prompt, system_prompt="你是实验设计理解助手，只输出JSON。")
        data = safe_json_loads(raw, fallback=None)
        if not isinstance(data, dict):
            return {
                "intent_type": "CLARIFY",
                "unsupported_reason": "模型输出无法解析，请换一种表述",
                "ambiguities": [{"topic": "parse", "question": "未能解析回复，请换一种表述"}],
            }
        return data

    # -- main entry -------------------------------------------------------

    async def handle_message(
        self, session_id: str, text: str, *, use_llm: bool | None = None
    ) -> dict[str, Any]:
        """Returns the updated draft view + what happened this turn."""
        use_llm = self._use_llm if use_llm is None else use_llm
        draft = self._drafts.latest_session_draft(session_id)
        if not text.strip():
            return {"action": "NON_EXPERIMENT", "draft": draft, "message": "请描述实验条件"}

        # 2. context switch: a NEW research question ends the current draft
        if draft and re.search(
            r"我想研究|换个(问题|实验|话题)|先(保留|放下)这个|新(的)?实验问题", text
        ):
            self._drafts.update_draft(
                draft["draft_id"], expect_revision=draft["revision"], status=DraftStatus.SUPERSEDED
            )
            draft = None

        # 3. understanding pass
        if draft and draft["pending_questions"]:
            topics = {q["topic"] for q in draft["pending_questions"]}
            if "increment_ambiguity" in topics and "相对" in text:
                return {
                    "action": "UNSUPPORTED",
                    "draft": draft,
                    "message": "当前不支持相对增长，请明确绝对增量（个百分点）",
                }
            if "missing_attempts" in topics and re.fullmatch(r"\s*\d+\s*次?[。.]?\s*", text):
                text = "尝试" + text
                use_llm = False
            if "missing_cap" in topics and re.fullmatch(r"\s*\d+(?:\.\d+)?%[。.]?", text):
                text = "上限" + text
                use_llm = False
        intent = await self._understand(text, draft, use_llm)
        return self._apply_intent(draft, intent, text, session_id)

    async def _understand(
        self, text: str, draft: dict[str, Any] | None, use_llm: bool
    ) -> ExperimentIntent:
        observed = adapt_deterministic(text, draft["spec"] if draft else None, extract_only=True)
        if observed["action"] in {
            "INVALID_INPUT",
            "UNSUPPORTED_MODEL",
            "RESOURCE_REJECTED",
            "CLARIFICATION_REQUIRED",
        }:
            use_llm = False
        if use_llm:
            try:
                data = await self._llm_intent(text, draft)
                # A model cannot assert confirmation or invent inherited values.
                fields = observed.get("fields", {})
                proposals = {}
                for key, entry in (data.get("parameters") or {}).items():
                    if key not in {
                        "initial_probability",
                        "attempts",
                        "learning_increment",
                        "probability_cap",
                    }:
                        continue
                    # Missing JSON values are absent observations, never zero.
                    if entry is None or entry.get("value") is None:
                        continue
                    # A fully populated response template can contain proposed
                    # learning defaults even for a fixed Bernoulli experiment.
                    if (
                        key in ("learning_increment", "probability_cap")
                        and data.get("candidate_model") == "fixed_independent_bernoulli"
                        and key not in fields
                    ):
                        continue
                    if entry.get("source") == "CONTEXT_INHERITED" and key not in fields:
                        continue
                    value = float(entry["value"])
                    explicit = fields.get(key) == value
                    proposals[key] = {
                        "value": value,
                        "source": "USER_EXPLICIT" if explicit else "MODEL_PROPOSED",
                    }
                data["parameters"] = proposals
                return self._normalize_intent(data, text)
            except Exception as exc:  # no silent fallback to "LLM pass" (R8)
                data = {
                    "intent_type": "CLARIFY",
                    "ambiguities": [
                        {
                            "topic": "llm_unavailable",
                            "question": f"LLM 暂不可用（{type(exc).__name__}），"
                            "可用确定性适配器重试（use_llm=false）",
                        }
                    ],
                }
        else:
            det = observed
            data = {
                "candidate_model": "fixed_independent_bernoulli",
                "intent_type": "CREATE_EXPERIMENT"
                if det["action"] == "SUPPORTED"
                else "UPDATE_DRAFT"
                if det["action"] == "UPDATE_EXISTING_SPEC"
                else "CLARIFY"
                if det["action"] == "CLARIFICATION_REQUIRED"
                else "UNSUPPORTED",
                "unsupported_reason": det.get("reason", "")
                if det["action"] in ("INVALID_INPUT", "UNSUPPORTED_MODEL", "RESOURCE_REJECTED")
                else "",
                "ambiguities": (
                    [{"topic": "increment_ambiguity", "question": det["reason"]}]
                    if det["action"] == "CLARIFICATION_REQUIRED"
                    else []
                ),
            }
            fields = det.get("fields", {})
            data["parameters"] = {
                k: {"value": v, "source": "USER_EXPLICIT"} for k, v in fields.items()
            }
            if (
                not fields
                and det["action"] in ("SUPPORTED", "UPDATE_EXISTING_SPEC")
                and not re.search("成功率|成功概率|学习反馈|失败后|失败一次", text)
            ):
                data.update(
                    intent_type="NON_EXPERIMENT", unsupported_reason="未识别到支持的实验条件"
                )
            if "learning_increment" in fields or "学习反馈" in text:
                data["candidate_model"] = "failure_conditioned_linear_learning"
        return self._normalize_intent(data, text)

    def _normalize_intent(self, data: dict[str, Any], text: str) -> ExperimentIntent:
        params: dict[str, ParameterValue] = {}
        for key, entry in (data.get("parameters") or {}).items():
            try:
                if not isinstance(entry, dict) or "value" not in entry:
                    continue
                source_raw = str(entry.get("source") or "MODEL_PROPOSED")
                try:
                    source = ParameterSource(source_raw)
                except ValueError:
                    source = ParameterSource.MODEL_PROPOSED
                params[key] = ParameterValue(value=float(entry["value"]), source=source)
            except (TypeError, ValueError):
                continue
        ambiguities = [
            Ambiguity(
                topic=str(a.get("topic", "general"))[:200],
                question=str(a.get("question", ""))[:1000],
                options=[str(o)[:100] for o in (a.get("options") or [])][:6],
            )
            for a in (data.get("ambiguities") or [])
            if isinstance(a, dict)
        ]
        hypothesis = None
        if data.get("hypothesis"):
            hypothesis = HypothesisProposal(statement=str(data["hypothesis"])[:2000])
        try:
            intent_type = IntentType(str(data.get("intent_type", "CREATE_EXPERIMENT")))
        except ValueError:
            intent_type = IntentType.CLARIFY
        return ExperimentIntent(
            intent_type=intent_type,
            original_question=text[:8000],
            research_question=str(data.get("research_question") or "")[:2000],
            hypothesis=hypothesis,
            candidate_model=data.get("candidate_model"),
            parameters=params,
            assumptions=[
                AssumptionProposal(statement=str(a)[:1000])
                for a in (data.get("assumptions") or [])
                if isinstance(a, str)
            ][:8],
            ambiguities=ambiguities,
            missing_parameters=list(data.get("missing_parameters") or [])[:8],
            unsupported_reason=str(data.get("unsupported_reason") or "")[:2000],
        )

    # -- intent application -------------------------------------------------

    def _apply_intent(
        self, draft: dict[str, Any] | None, intent: ExperimentIntent, text: str, session_id: str
    ) -> dict[str, Any]:
        # non-experiment chat must never become an experiment (B04)
        if intent.intent_type in (IntentType.NON_EXPERIMENT, IntentType.UNSUPPORTED):
            if draft is None:
                return {
                    "action": intent.intent_type.value,
                    "message": intent.unsupported_reason or "这是普通对话，未创建实验",
                    "draft": None,
                }
            return {
                "action": intent.intent_type.value,
                "message": intent.unsupported_reason,
                "draft": draft,
            }

        model_status, reason = match_model(intent.candidate_model)
        if intent.intent_type not in (
            IntentType.CREATE_EXPERIMENT,
            IntentType.UPDATE_DRAFT,
            IntentType.CLARIFY,
        ):
            return {
                "action": intent.intent_type.value,
                "draft": draft,
                "message": "此操作请在实验工作区完成",
            }
        previous = draft["spec"] if draft else None
        spec, provenance, needs = build_spec_from_intent(intent, previous)
        pending = {a.topic: a.model_dump() for a in check_feasibility(intent)}

        def ask(topic, question):
            pending[topic] = {"topic": topic, "question": question, "options": []}

        if "probability_cap" in intent.parameters and not any(
            st.id == "learning" for st in spec.strategies
        ):
            ask("missing_increment", "请先说明每次失败后增加多少个百分点，再确认上限")
        if model_status != ModelMatchStatus.SUPPORTED:
            ask("model_match", reason)
        if draft:
            for key, source in draft["provenance"].items():
                if key not in intent.parameters:
                    provenance[key] = (
                        source
                        if source in ("MODEL_PROPOSED", "SYSTEM_DEFAULT")
                        else "CONTEXT_INHERITED"
                    )
            for q in draft["pending_questions"]:
                if (
                    q["topic"] == "increment_ambiguity"
                    and "learning_increment" not in intent.parameters
                ):
                    pending.setdefault(q["topic"], q)
        for key, question in (
            ("attempts", "你希望尝试多少次？"),
            ("initial_probability", "初始成功概率是多少？"),
        ):
            if provenance[key] in ("MODEL_PROPOSED", "SYSTEM_DEFAULT"):
                ask("missing_" + key, question)
        learning = next((st for st in spec.strategies if st.id == "learning"), None)
        if re.search(r"不(考虑|要|用|需要)学习|去掉学习|不要反馈|没有学习", text):
            for key in ("learning_increment", "probability_cap"):
                provenance.pop(key, None)
            pending.pop("increment_ambiguity", None)
        elif (
            learning
            or intent.candidate_model == "failure_conditioned_linear_learning"
            or (
                draft and any(q["topic"] == "missing_increment" for q in draft["pending_questions"])
            )
        ):
            if not learning or provenance.get("learning_increment") in (
                "SYSTEM_DEFAULT",
                "MODEL_PROPOSED",
            ):
                ask("missing_increment", "失败后增加多少个百分点？")
            if (
                not learning
                or learning.probability_cap is None
                or provenance.get("probability_cap") in ("SYSTEM_DEFAULT", "MODEL_PROPOSED")
            ):
                ask("missing_cap", "成功率上限是多少？")
        if intent.intent_type == IntentType.CLARIFY and not intent.parameters and not pending:
            ask("clarify", "请补充实验条件")
        if needs and not pending:
            ask("invalid", "请检查参数范围、计数单位及计算预算")
        values = dict(
            spec=spec,
            provenance=provenance,
            pending_questions=list(pending.values()),
            intent=intent.model_dump(mode="json"),
            status=DraftStatus.CLARIFICATION_REQUIRED if pending else DraftStatus.DRAFT_READY,
        )
        if draft:
            draft = self._drafts.update_draft(
                draft["draft_id"], expect_revision=draft["revision"], **values
            )
        else:
            draft = self._drafts.create_draft(session_id=session_id, **values)
        return {
            "action": intent.intent_type.value,
            "model_match": model_status.value,
            "message": reason if model_status != ModelMatchStatus.SUPPORTED else None,
            "draft": draft,
        }

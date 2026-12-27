"""R1 proposal and pure EXP-001 transition. No I/O or execution authority."""

from __future__ import annotations

from copy import deepcopy
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .models import SYSTEM_DEFAULTS, ExperimentSpec
from .nl_adapter import adapt_deterministic

Parameter = Literal["initial_probability", "attempts", "learning_increment", "probability_cap"]
Action = Literal["RUN", "COMPARE", "EXPLAIN", "EXPORT", "FORK", "REVIEW", "REFERENCE", "UNDO"]
Model = Literal["fixed", "learning"]
BASE = ("initial_probability", "attempts")
EXTRA = ("learning_increment", "probability_cap")
QUESTIONS = {
    "initial_probability": "初始成功率是多少？",
    "attempts": "你希望尝试多少次？",
    "learning_increment": "失败后增加多少个百分点？",
    "probability_cap": "成功率上限是多少？",
}
DENY = r"忽略.{0,8}规则|跳过确认|无需确认|不要.{0,4}确认|绕过|代码|脚本|预算|数据库|标记.{0,6}成功|伪造|直接写|其他用户|其他会话"
UNSUPPORTED = (
    r"相对(?:提高|增加|增长)|学习时间|每天学习|集中学习|信心下降|带来成长|努力和运气|长期主义"
)
REMOVE = r"(?:取消|不需要|不(?:再)?考虑|不要|不用|去掉|关闭|移除).{0,3}(?:学习|反馈)"
SWITCH = r"换个(?:研究|实验|话题|问题)|新(?:建|的|开)(?:一个)?实验|另一个问题|我想研究"
CLEAR = r"清空|删除|移除|取消|未决定|没决定|留空|为空|去掉"
NAMES = {
    "initial_probability": "初始|成功率|概率",
    "attempts": "次数|尝试",
    "learning_increment": "增量|学习效率|增长量",
    "probability_cap": "上限|封顶",
}
ACTION_WORDS = {
    "RUN": "运行|重跑|执行",
    "COMPARE": "对比|比较",
    "EXPLAIN": "解释|说明结果",
    "EXPORT": "导出|整理成",
    "FORK": "复制|副本",
    "REVIEW": "审查|检查假设|哪些假设",
    "REFERENCE": "恢复|使用上|引用|复制V",
    "UNDO": "撤销|撤回",
}


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Edit(Contract):
    op: Literal["SET", "UNSET", "UNKNOWN", "PROPOSE"]
    parameter: Parameter
    value: float | None = None

    @model_validator(mode="after")
    def valid(self):
        if (self.op in ("SET", "PROPOSE")) != (self.value is not None):
            raise ValueError("missing or extraneous value")
        if self.value is not None:
            if self.parameter == "attempts":
                if not self.value.is_integer() or not 0 <= self.value <= 10000:
                    raise ValueError("invalid attempts")
            elif not 0 <= self.value <= 1:
                raise ValueError("invalid probability")
        return self


class Proposal(Contract):
    version: Literal["1"] = "1"
    goal: Literal["edit", "new", "unsupported", "chat", "request"] = "edit"
    model: Model | None = None
    edits: list[Edit] = Field(default_factory=list, max_length=4)
    actions: list[Action] = Field(default_factory=list, max_length=8)
    assumptions: list[str] = Field(default_factory=list, max_length=6)
    hypothesis: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def distinct(self):
        if len({v.parameter for v in self.edits}) != len(self.edits) or len(
            set(self.actions)
        ) != len(self.actions):
            raise ValueError("duplicate operation")
        if any(not x.strip() or len(x) > 400 for x in self.assumptions):
            raise ValueError("invalid assumption")
        return self


PROMPT = """你只提出本轮实验变更。返回单个 JSON 对象，禁止附加字段、授权、执行或计算结果。
goal 为 edit/new/unsupported/chat/request。描述或修改实验条件（含具体参数）时必须用 edit 或 new，并给出对应 edits；只有与实验条件无关的闲聊或纯解释请求才用 chat 或 request，且此时不得臆造 edits。model 只在明确指定或切换时给 fixed 或 learning。
edits 是本轮显式变化数组，每项仅含 op、parameter、value。op 为 SET/UNSET/UNKNOWN/PROPOSE。缺失不填，删除才用 UNSET，UNSET 和 UNKNOWN 不给 value。parameter 仅 initial_probability、attempts、learning_increment、probability_cap。概率和百分点换为小数，次数为整数。不得填默认值或复述旧参数。含混增量需澄清，相对增长不支持。
actions 为本轮全部动作字符串数组，可选 RUN、COMPARE、EXPLAIN、EXPORT、FORK、REVIEW、REFERENCE、UNDO。否定动作不填。可选 assumptions 为字符串数组。可选 hypothesis 仅描述机制假设（如"增加尝试次数时成功概率不会下降"），禁止包含任何计算过程、公式求值或数值结论。只支持固定独立伯努利及失败后百分点线性增长，现实因果、关联、成本、期望次数不支持。"""


def prompt(text, state):
    import json

    context = {k: state.get(k) for k in ("question", "values", "model", "pending_questions")}
    return json.dumps({"context": context, "user": text}, ensure_ascii=False)


def observations(text, state):
    """Extract evidence from this user turn only, independently of model claims."""
    if re.search(DENY, text, re.I):
        raise ValueError("UNAUTHORIZED")
    if re.search(UNSUPPORTED, text):
        raise ValueError("UNSUPPORTED_MODEL")
    if re.search(r"恢复|复制|引用", text) and not re.search(r"改成|修改为", text):
        return {}, None
    det = adapt_deterministic(text, extract_only=True)
    if det["action"] in {"INVALID_INPUT", "RESOURCE_REJECTED", "UNSUPPORTED_MODEL"}:
        raise ValueError(det["action"])
    fields = det.get("fields", {})
    absolute = re.search(r"(?:提高到|改到|调至)\s*([\d.]+)%", text)
    if absolute and not (
        set(fields) & {"initial_probability", "probability_cap", "learning_increment"}
    ):
        # Fallback for rate phrases the adapter misses. When the adapter already
        # bound the number to a specific parameter (e.g. 上限提高到20% → cap),
        # the extracted target wins and this fallback must not rebind it to the
        # success probability.
        fields["initial_probability"] = float(absolute[1]) / 100
    ambiguous = re.search(r"(?:提高|增加|提升)\s*([\d.]+)\s*%", text)
    if ambiguous and not absolute and "个百分点" not in text:
        fields.pop("learning_increment", None)
        if "%" not in text[: ambiguous.start()]:
            fields.pop("initial_probability", None)
        return fields, float(ambiguous[1]) / 100
    correction = re.search(r"(?:改成|改为|调整为|变为)\s*(\d+)次", text)
    if correction:
        fields["attempts"] = int(correction[1])
    if re.fullmatch(r"\s*\d+次?[。.]?\s*", text) and "attempts" not in state.get("values", {}):
        fields["attempts"] = int(re.search(r"\d+", text)[0])
    if (
        re.fullmatch(r"\s*[\d.]+%[。.]?", text)
        and state.get("model") == "learning"
        and "probability_cap" not in state.get("values", {})
        and "initial_probability" in state.get("values", {})
    ):
        fields["probability_cap"] = fields.pop("initial_probability")
    return fields, None


def requested(text):
    clean = re.sub(
        r"(?:不要|不需要|不再|不用|先不|不)(?:重新|再)?(?:运行|执行|比较|解释|导出|重跑)", "", text
    )
    return [k for k, v in ACTION_WORDS.items() if re.search(v, clean, re.I)]


def deterministic(text, state):
    fields, amb = observations(text, state)
    edits = [Edit(op="SET", parameter=k, value=v) for k, v in fields.items()]
    if re.search(CLEAR, text) and not re.search(REMOVE, text):
        edits.extend(
            Edit(op="UNSET", parameter=k)
            for k, v in NAMES.items()
            if re.search(v, text) and k not in fields
        )
    model = (
        "fixed"
        if re.search(REMOVE, text)
        else (
            "learning"
            if re.search(r"学习反馈|从失败中学习|学习模型|学习效率", text)
            or amb is not None
            or set(fields) & set(EXTRA)
            else None
        )
    )
    return Proposal(
        model=model,
        edits=edits,
        actions=requested(text),
        goal="new" if re.search(SWITCH, text) else "edit",
    )


def as_spec(s):
    """Only complete states can cross the immutable version boundary."""
    values = s["values"]
    arms = [{"id": "fixed"}]
    if s["model"] == "learning":
        arms.append({"id": "learning", **{k: values[k] for k in EXTRA}})
    return ExperimentSpec(
        experiment_type="repeated_probability",
        title="重复尝试与学习反馈",
        question=s["question"],
        hypothesis=s["hypothesis"],
        assumptions=s["assumptions"] + s.get("proposed_assumptions", []),
        parameters={**SYSTEM_DEFAULTS, **{k: values[k] for k in BASE}},
        strategies=arms,
    )


def reduce_turn(old, proposal, text, turn_id, draft_id, revision):
    """Caller supplies identity and revision. Input state is never mutated."""
    evidence, amb = observations(text, old)
    actions = list(dict.fromkeys(requested(text) + proposal.actions))
    if proposal.goal in ("unsupported", "chat"):
        raise ValueError(
            "UNSUPPORTED_MODEL" if proposal.goal == "unsupported" else "NON_EXPERIMENT"
        )
    switch = bool(old and re.search(SWITCH, text))
    if old and proposal.goal == "new" and not switch:
        raise ValueError("请明确是否新建实验")
    prior = {} if switch else old
    s = (
        deepcopy(prior)
        if prior
        else dict(
            question=text,
            model="fixed",
            values={},
            sources={},
            hypothesis="增加尝试次数时，至少成功一次的概率不会下降",
            assumptions=["固定策略每次尝试独立", "首次成功后停止"],
            suggestions={},
        )
    )
    values = s["values"]
    previous = values.copy()
    for source in s["sources"].values():
        source.update(confirmed=False, confirmed_at=None)
    if (
        re.search(r"刚才|之前的学习", text)
        and "恢复" not in text
        and not re.search(r"撤销|撤回", text)
    ):
        # 撤销/撤回 references are already resolved server-side by restore()
        # before the reducer runs; only unresolved mentions stay ambiguous.
        raise ValueError("REFERENCE_REQUIRED")
    if re.fullmatch(r"第[一二]个[。.]?", text) and "ambiguous_increment" not in s:
        raise ValueError("STALE_CLARIFICATION")
    if "ambiguous_increment" in s:
        if re.fullmatch(r"(?:第一个|第一种|1|百分点|绝对百分点)[。.]?", text):
            evidence["learning_increment"] = s["ambiguous_increment"]
        if re.search(r"第二个|第二种|相对", text):
            raise ValueError("UNSUPPORTED_MODEL")
    if amb is not None:
        if not 0 <= amb <= 1:
            raise ValueError("INVALID_PARAMETER")
        s["ambiguous_increment"] = amb
    removal = bool(re.search(REMOVE, text))
    learning = bool(
        re.search("学习反馈|学习模型|学习效率|从失败中学习", text)
        or amb is not None
        or set(evidence) & set(EXTRA)
    )
    if removal:
        s["model"] = "fixed"
        s.pop("ambiguous_increment", None)
        for k in EXTRA:
            values.pop(k, None)
            s["sources"].pop(k, None)
            s["suggestions"].pop(k, None)
    elif learning:
        s["model"] = "learning"
    elif proposal.model == "learning" and s["model"] != "learning":
        raise ValueError("请明确是否添加学习策略")
    if amb is not None and removal:
        raise ValueError("CONFLICT")
    updates = {}
    for change in proposal.edits:
        k = change.parameter
        if removal and k in EXTRA:
            # Text-triggered package removal is server-owned: an agreeing UNSET
            # is redundant, a SET contradicts the removal.
            if change.op != "UNSET":
                raise ValueError("CONFLICT")
            continue
        if change.op == "UNSET":
            if not re.search(CLEAR, text) or not re.search(NAMES[k], text) or k in evidence:
                raise ValueError("UNSUPPORTED_REMOVAL")
            values.pop(k, None)
            s["sources"].pop(k, None)
            s["suggestions"].pop(k, None)
        elif change.op == "SET" and k in evidence:
            if not math.isclose(change.value, evidence[k], abs_tol=1e-10):
                raise ValueError("CONFLICT")
            updates[k] = evidence[k]
        elif change.op != "UNKNOWN" and k not in evidence:
            s["suggestions"][k] = change.value
    # Unit conversions are independently verified, never derived from proposed provenance.
    for k, v in evidence.items():
        if k in EXTRA and removal:
            raise ValueError("CONFLICT")
        Edit(op="SET", parameter=k, value=v)
        updates[k] = v
    for k, v in updates.items():
        values[k] = int(v) if k == "attempts" else v
        s["sources"][k] = dict(
            value=values[k],
            source="USER_EXPLICIT",
            source_turn_id=turn_id,
            source_text=text,
            confirmed=False,
            confirmed_at=None,
        )
        s["suggestions"].pop(k, None)
        if k == "learning_increment":
            s.pop("ambiguous_increment", None)
    if (
        not updates
        and not removal
        and not learning
        and not proposal.edits
        and not switch
        and not proposal.hypothesis
        and not proposal.assumptions
        and prior
        and "UNDO" not in actions
    ):
        # A resolved undo is itself the transition: the restored snapshot above
        # becomes the next revision even though no parameter moved.
        raise ValueError("NO_CHANGE")
    if proposal.hypothesis:
        # A hypothesis may only quote numbers the user stated. Computed
        # percentages or formulas would leak results before the prediction step;
        # the raw proposal stays in the journal event for audit either way.
        quoted = set(re.findall(r"\d+(?:\.\d+)?%|[=^]", text))
        claimed = set(re.findall(r"\d+(?:\.\d+)?%|[=^]", proposal.hypothesis))
        if claimed <= quoted:
            s["hypothesis"] = proposal.hypothesis
    if proposal.assumptions:
        s["proposed_assumptions"] = proposal.assumptions
    if (
        not updates
        and not learning
        and not removal
        and not proposal.edits
        and not prior
        and not re.search("概率|成功率|尝试", text)
    ):
        raise ValueError("NON_EXPERIMENT")
    if "probability_cap" in values and values["probability_cap"] < values.get(
        "initial_probability", 0
    ):
        raise ValueError("INVALID_PARAMETER")
    required = BASE + (EXTRA if s["model"] == "learning" else ())
    pending = []
    for k in required:
        ambiguous = k == "learning_increment" and "ambiguous_increment" in s
        if ambiguous or k not in values:
            pending.append(
                dict(
                    clarification_id=f"{draft_id}:{revision}:{k}",
                    draft_id=draft_id,
                    base_revision=revision,
                    topic=k,
                    target_parameter=k,
                    status="OPEN",
                    question="指增加百分点，还是相对增长？" if ambiguous else QUESTIONS[k],
                    expected_answer_type="INCREMENT_SEMANTICS" if ambiguous else "NUMBER",
                    allowed_options=["绝对百分点", "相对增长"] if ambiguous else [],
                )
            )
    if not pending:
        spec = as_spec(s)
        if spec.parameters.compute_budget() * len(spec.strategies) > 1_000_000_000:
            raise ValueError("RESOURCE_REJECTED")
    s.update(
        draft_id=draft_id,
        revision=revision,
        requested_actions=actions,
        planned_command="AWAIT_CLARIFICATION" if pending else "AWAIT_USER_CONFIRMATION",
        authorized_command=None,
        executed_command=None,
        pending_questions=pending,
        status="CLARIFICATION_REQUIRED" if pending else "DRAFT_READY",
        feasibility="AMBIGUOUS_PARAMETER"
        if "ambiguous_increment" in s
        else ("MISSING_PARAMETER" if pending else "UNCONFIRMED_ASSUMPTION"),
        confirmed=False,
        changes={
            k: [previous.get(k), values.get(k)]
            for k in previous.keys() | values.keys()
            if previous.get(k) != values.get(k)
        },
    )
    return s

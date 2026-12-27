"""Experiment Intelligence (S0.2B): intent contract, model matching and
parameter provenance.

Layering (B02): the LLM may only PROPOSE an ExperimentIntent; every
scientific decision — model existence, capability, ranges, units, budgets,
executability — is decided here by deterministic code (R03, R09, R16, R17).

Provenance (B06): every parameter carries an explicit source. Scientific
parameters that change the meaning of the experiment (learning_increment,
probability_cap) are never silently defaulted — they stay MODEL_PROPOSED
until the user confirms (F-09 closure).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

# ---------------------------------------------------------------------------
# Parameter provenance
# ---------------------------------------------------------------------------


class ParameterSource(str, Enum):
    USER_EXPLICIT = "USER_EXPLICIT"
    CONTEXT_INHERITED = "CONTEXT_INHERITED"
    SYSTEM_DEFAULT = "SYSTEM_DEFAULT"
    DETERMINISTIC_DERIVED = "DETERMINISTIC_DERIVED"
    MODEL_PROPOSED = "MODEL_PROPOSED"
    USER_CONFIRMED = "USER_CONFIRMED"


# Parameters whose default changes the SCIENTIFIC meaning (not just cost).
# These must never be silently injected as SYSTEM_DEFAULT.
SCIENTIFIC_PARAMETERS = frozenset(
    {"learning_increment", "probability_cap", "initial_probability", "attempts"}
)


class ParameterValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: float
    source: ParameterSource


# ---------------------------------------------------------------------------
# Intent contract
# ---------------------------------------------------------------------------


class IntentType(str, Enum):
    CREATE_EXPERIMENT = "CREATE_EXPERIMENT"
    UPDATE_DRAFT = "UPDATE_DRAFT"
    FORK_VERSION = "FORK_VERSION"
    COMPARE_STRATEGIES = "COMPARE_STRATEGIES"
    COMPARE_VERSIONS = "COMPARE_VERSIONS"
    RERUN = "RERUN"
    EXPLAIN_RESULT = "EXPLAIN_RESULT"
    REVIEW_ASSUMPTIONS = "REVIEW_ASSUMPTIONS"
    PROPOSE_HYPOTHESIS = "PROPOSE_HYPOTHESIS"
    CLARIFY = "CLARIFY"
    EXPORT_FINDING = "EXPORT_FINDING"
    UNSUPPORTED = "UNSUPPORTED"
    NON_EXPERIMENT = "NON_EXPERIMENT"


class ModelMatchStatus(str, Enum):
    SUPPORTED = "SUPPORTED"
    SUPPORTED_WITH_ASSUMPTIONS = "SUPPORTED_WITH_ASSUMPTIONS"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    UNSUPPORTED_MODEL = "UNSUPPORTED_MODEL"
    INSUFFICIENT_INFORMATION = "INSUFFICIENT_INFORMATION"
    INVALID_INPUT = "INVALID_INPUT"
    RESOURCE_REJECTED = "RESOURCE_REJECTED"


class HypothesisProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str = Field(min_length=1, max_length=2000)
    source: ParameterSource = ParameterSource.MODEL_PROPOSED
    requires_confirmation: bool = True


class AssumptionProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statement: str = Field(min_length=1, max_length=1000)
    source: ParameterSource = ParameterSource.MODEL_PROPOSED
    requires_confirmation: bool = True


class Ambiguity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=1000)
    options: list[str] = Field(default_factory=list)


class ExperimentIntent(BaseModel):
    """The structured output of one understanding pass. Never executed
    directly: execution_allowed only flips server-side after user
    confirmation (R17)."""

    model_config = ConfigDict(extra="forbid")

    intent_type: IntentType
    original_question: str = Field(min_length=1, max_length=8000)
    research_question: str = Field(default="", max_length=2000)
    hypothesis: HypothesisProposal | None = None
    candidate_model: str | None = None
    parameters: dict[str, ParameterValue] = Field(default_factory=dict)
    assumptions: list[AssumptionProposal] = Field(default_factory=list)
    ambiguities: list[Ambiguity] = Field(default_factory=list)
    missing_parameters: list[str] = Field(default_factory=list)
    unsupported_reason: str = Field(default="", max_length=2000)
    execution_allowed: bool = False  # server-side flag only


# ---------------------------------------------------------------------------
# Model registry (B05) — only genuinely implemented models are registered
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ModelCard:
    model_id: str
    model_version: str
    description: str
    supported_questions: tuple[str, ...]
    required_parameters: tuple[str, ...]
    optional_parameters: tuple[str, ...]
    scientific_optional_parameters: tuple[str, ...]  # require user confirmation
    assumptions: tuple[str, ...]
    limitations: tuple[str, ...]
    output_metrics: tuple[str, ...]
    execution_backend: str


MODEL_CARDS: dict[str, ModelCard] = {
    "fixed_independent_bernoulli": ModelCard(
        model_id="fixed_independent_bernoulli",
        model_version="1.0",
        description="独立重复伯努利试验，固定单次成功概率；回答『至少成功一次的概率』类问题。",
        supported_questions=(
            "P(at least one success in n independent attempts with fixed p)",
            "累计成功概率曲线",
            "Monte Carlo 估计与置信区间",
        ),
        required_parameters=("initial_probability", "attempts"),
        optional_parameters=("simulations", "seed"),
        scientific_optional_parameters=(),
        assumptions=(
            "各次尝试相互独立",
            "单次成功概率保持不变",
            "成功后本轮停止",
        ),
        limitations=(
            "不支持尝试之间的相关性",
            "不支持概率随失败变化的学习模型（请使用 learning 模型）",
            "不支持期望成功次数类问题（那是另一个量）",
        ),
        output_metrics=(
            "analytical_probability",
            "simulated_probability",
            "probability_curve",
            "convergence_curve",
        ),
        execution_backend="trusted_engine_inprocess",
    ),
    "failure_conditioned_linear_learning": ModelCard(
        model_id="failure_conditioned_linear_learning",
        model_version="1.0",
        description="独立试验 + 每次失败后成功率按固定绝对增量线性提高，"
        "含概率上限；p_i = min(cap, p0 + (i-1)*delta)。",
        supported_questions=(
            "失败反馈如何改变累计成功概率",
            "固定概率与学习反馈策略对比",
        ),
        required_parameters=("initial_probability", "attempts"),
        optional_parameters=("simulations", "seed"),
        # 学习增量与上限直接改变实验科学含义 → 必须用户确认（F-09 修复）
        scientific_optional_parameters=("learning_increment", "probability_cap"),
        assumptions=(
            "各次尝试相互独立",
            "学习效果以固定绝对概率增量表示",
            "学习效果仅在失败后产生",
            "成功后本轮停止",
        ),
        limitations=(
            "学习率是人为设置的参数，不是已被现实验证的规律",
            "不支持相对（乘法）增量",
            "不支持学习效率衰减/疲劳模型",
            "不考虑时间与资源成本",
        ),
        output_metrics=(
            "analytical_probability",
            "simulated_probability",
            "probability_curve",
            "condition_success_curve",
            "strategy_comparison",
        ),
        execution_backend="trusted_engine_inprocess",
    ),
}

# LLM-visible registry digest (prompt injection is a summary, not code)
MODEL_REGISTRY_SUMMARY = "\n".join(
    f"- {c.model_id}: {c.description} 必需参数: {', '.join(c.required_parameters)}"
    for c in MODEL_CARDS.values()
)


def match_model(candidate: str | None) -> tuple[ModelMatchStatus, str]:
    """Deterministic model matching. Only registered ids ever match."""
    if not candidate:
        return ModelMatchStatus.INSUFFICIENT_INFORMATION, "未识别候选模型"
    card = MODEL_CARDS.get(candidate)
    if card is None:
        return (
            ModelMatchStatus.UNSUPPORTED_MODEL,
            f"模型 '{candidate}' 未注册；当前仅支持: " + ", ".join(MODEL_CARDS),
        )
    return ModelMatchStatus.SUPPORTED, card.description


def check_feasibility(intent: ExperimentIntent) -> list[Ambiguity]:
    """Deterministic feasibility/ambiguity checks (B10). Extends whatever
    the LLM proposed with hard-coded science guards."""
    ambiguities = list(intent.ambiguities)
    params = {k: v.value for k, v in intent.parameters.items()}
    if intent.candidate_model in (None, *MODEL_CARDS):
        p = params.get("initial_probability")
        if p is not None and (p < 0 or p > 1):
            ambiguities.append(
                Ambiguity(
                    topic="initial_probability_range",
                    question=f"成功概率 {p} 超出 [0,1]，请确认数值",
                )
            )
    return ambiguities

"""Experiment domain models — the ExperimentSpec formal contract (S0.1).

Pydantic v2 models shared by the API layer, the engines and the store.
Validation here is the first gate; the engines re-validate budget-level
constraints server-side. LLM output may only *propose* an instance of these
models — nothing downstream trusts unvalidated dicts.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0"

EXPERIMENT_TYPES: tuple[str, ...] = ("repeated_probability",)
ENGINE_NAME = "deterministic_probability_engine_v1"

# Overall compute budget: attempts x simulations, plus the simulations cap.
MAX_ATTEMPTS = 10_000
MAX_SIMULATIONS = 1_000_000
MAX_ATTEMPTS_TIMES_SIMULATIONS = 1_000_000_000
MAX_LEARNING_INCREMENT = 1.0
MAX_SEED = 2**63 - 1


class ExperimentErrorCode(str, Enum):
    """Stable machine-readable error codes returned by the API."""

    UNSUPPORTED_EXPERIMENT_TYPE = "unsupported_experiment_type"
    UNSUPPORTED_ENGINE = "unsupported_engine"
    INVALID_PARAMETER = "invalid_parameter"
    RESOURCE_REJECTED = "resource_rejected"
    INVALID_SPEC = "invalid_spec"
    NOT_FOUND = "not_found"
    VERSION_FROZEN = "version_frozen"
    PREDICTION_EXISTS = "prediction_exists"
    RUN_CONFLICT = "run_conflict"
    ENGINE_FAILED = "engine_failed"


class ProbabilityParameters(BaseModel):
    """Validated parameters for the ``repeated_probability`` experiment type."""

    model_config = ConfigDict(extra="forbid", strict=True)

    initial_probability: float = Field(ge=0.0, le=1.0)
    attempts: int = Field(ge=0, le=MAX_ATTEMPTS)
    simulations: int = Field(ge=1, le=MAX_SIMULATIONS)
    seed: int = Field(ge=0, le=MAX_SEED)

    @field_validator("initial_probability")
    @classmethod
    def _reject_nan_inf(cls, value: float) -> float:
        if math.isnan(value) or math.isinf(value):
            raise ValueError("initial_probability must be a finite number")
        return value

    def compute_budget(self) -> int:
        return self.attempts * self.simulations

    @model_validator(mode="after")
    def _check_budget(self) -> "ProbabilityParameters":
        if self.compute_budget() > MAX_ATTEMPTS_TIMES_SIMULATIONS:
            raise ValueError(
                "parameter combination exceeds compute budget: "
                f"attempts({self.attempts}) x simulations({self.simulations}) "
                f"> {MAX_ATTEMPTS_TIMES_SIMULATIONS}"
            )
        return self


class StrategySpec(BaseModel):
    """One strategy arm of the experiment."""

    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(min_length=1, max_length=64)
    learning_increment: float = Field(default=0.0, ge=0.0, le=MAX_LEARNING_INCREMENT)
    probability_cap: float | None = Field(default=None, ge=0.0, le=1.0)

    @field_validator("learning_increment", "probability_cap")
    @classmethod
    def _reject_nan_inf(cls, value):
        if value is not None and (math.isnan(value) or math.isinf(value)):
            raise ValueError("strategy parameters must be finite numbers")
        return value

    @model_validator(mode="after")
    def _check_cap(self) -> "StrategySpec":
        if self.probability_cap is not None:
            if self.probability_cap < self.learning_increment and self.learning_increment > 0:
                raise ValueError("probability_cap must be >= learning_increment")
        return self


class ExperimentSpec(BaseModel):
    """The minimal formal experiment contract."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = SCHEMA_VERSION
    experiment_type: Literal["repeated_probability"]
    title: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1)
    hypothesis: str = Field(default="")
    assumptions: list[str] = Field(default_factory=list)
    parameters: ProbabilityParameters
    strategies: list[StrategySpec] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def _unique_strategy_ids(self) -> "ExperimentSpec":
        ids = [s.id for s in self.strategies]
        if len(ids) != len(set(ids)):
            raise ValueError("strategy ids must be unique")
        return self

    def spec_digest(self) -> str:
        """Stable SHA-256 over the canonical JSON of the scientific content.

        Deliberately excludes nothing: the spec itself contains no timestamps.
        """
        import hashlib
        import json

        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Run / result models
# ---------------------------------------------------------------------------


class RunStatus(str, Enum):
    CREATED = "CREATED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    TIMEOUT = "TIMEOUT"
    INTERRUPTED = "INTERRUPTED"

    @classmethod
    def terminal(cls) -> frozenset["RunStatus"]:
        return frozenset({cls.SUCCEEDED, cls.FAILED, cls.CANCELLED, cls.TIMEOUT, cls.INTERRUPTED})

    def is_terminal(self) -> bool:
        return self in self.terminal()


# ---------------------------------------------------------------------------
# Execution budget (A06 — server-side resource admission, R09)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExecutionBudget:
    """Conservative single-host development budget. Server-enforced only;
    the LLM can never raise it (R09). Values are sized from real
    measurements: ~10^8 work units ≈ 1.2s ≈ 80MB per batch at 10^7 cells."""

    max_attempts: int = 10_000
    max_simulations: int = 1_000_000
    max_work_units: int = 1_000_000_000  # attempts × simulations
    max_runtime_seconds: int = 120  # per run, wall clock
    max_memory_bytes: int = 256 * 1024 * 1024  # per run, draws matrix
    max_output_bytes: int = 8 * 1024 * 1024  # response JSON cap
    max_concurrent_runs: int = 2
    max_pending_runs: int = 8

    def estimate_memory_bytes(self, attempts: int, batch_rows: int = 50_000) -> int:
        # draws matrix: rows × attempts float64
        return batch_rows * max(attempts, 1) * 8

    def estimate_runtime_seconds(self, work_units: int) -> int:
        # measured ~1.2s per 10^8 units on the dev host; add 50% headroom
        return max(1, int(work_units / 100_000_000 * 1.8)) + 2


DEFAULT_BUDGET = ExecutionBudget()

# Canonical system-default configuration values (B06): simulations/seed are
# transparent cost defaults; scientific parameters are NOT defaultled here.
SYSTEM_DEFAULTS = {
    "simulations": 100000,
    "seed": 42,
}


class CurvePoint(BaseModel):
    model_config = ConfigDict(extra="forbid")
    x: float
    y: float


class StrategyResult(BaseModel):
    """Per-strategy scientific result. ``result_digest`` covers exactly the
    scientific content (no run_id / timestamps) so reruns are comparable."""

    model_config = ConfigDict(extra="forbid")

    strategy_id: str
    strategy: StrategySpec
    analytical_probability: float
    simulated_probability: float
    simulations: int
    success_count: int
    failure_count: int
    standard_error: float
    ci95_low: float
    ci95_high: float
    seed: int
    rng_algorithm: str
    probability_curve: list[CurvePoint]
    convergence_curve: list[CurvePoint]
    condition_success_curve: list[CurvePoint]
    check_passed: bool
    check_rule: str
    result_digest: str


class ExperimentResultEnvelope(BaseModel):
    """Full structured result of one run across all strategies."""

    model_config = ConfigDict(extra="forbid")

    parameters: ProbabilityParameters
    strategies: list[StrategyResult]
    engine_name: str = ENGINE_NAME
    engine_version: str = "1.0"
    numpy_version: str = ""
    python_version: str = ""


class PredictionCreate(BaseModel):
    """A personal prediction recorded BEFORE seeing results."""

    model_config = ConfigDict(extra="forbid")

    strategy_id: str = Field(min_length=1, max_length=64)
    predicted_probability: float = Field(ge=0.0, le=1.0)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    reasoning: str = Field(default="", max_length=4000)

    @field_validator("predicted_probability", "confidence")
    @classmethod
    def _reject_nan(cls, value: float) -> float:
        if math.isnan(value) or math.isinf(value):
            raise ValueError("prediction values must be finite")
        return value


class PredictionTiming(str, Enum):
    PRE_RESULT = "PRE_RESULT"
    POST_RESULT = "POST_RESULT"
    SKIPPED = "SKIPPED"


class PredictionRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prediction_id: str
    experiment_id: str
    version_id: str
    strategy_id: str
    predicted_probability: float
    confidence: float
    reasoning: str
    created_at: str
    prediction_timing: PredictionTiming

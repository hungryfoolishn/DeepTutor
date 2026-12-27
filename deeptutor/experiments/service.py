"""Experiment application service — server-side authority (R9).

Owns the full experiment lifecycle: create, freeze versions, record
predictions (before results), execute runs through the trusted engine,
and expose comparison/export. All state transitions are validated and
persisted here; API routers are thin adapters over this service.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from deeptutor.experiments import engine
from deeptutor.experiments.models import (
    DEFAULT_BUDGET,
    ENGINE_NAME,
    EXPERIMENT_TYPES,
    ExecutionBudget,
    ExperimentErrorCode,
    ExperimentResultEnvelope,
    ExperimentSpec,
    PredictionCreate,
    RunStatus,
)
from deeptutor.experiments.store import (
    ExperimentStore,
    IdempotencyConflict,
    get_experiment_store,
)


class ExperimentError(Exception):
    """Domain error carrying a stable machine-readable code."""

    def __init__(self, code: ExperimentErrorCode, message: str) -> None:
        super().__init__(message)
        self.error_code = code.value
        self.message = message


@dataclass(frozen=True)
class RunOutcome:
    run_id: str
    status: str
    result: ExperimentResultEnvelope | None
    result_digest: str
    reused: bool


class ExperimentService:
    def __init__(self, store: ExperimentStore | None = None) -> None:
        self._store = store if store is not None else get_experiment_store()

    # -- creation -----------------------------------------------------------

    def create_experiment(self, spec: ExperimentSpec) -> dict[str, Any]:
        if spec.experiment_type not in EXPERIMENT_TYPES:
            raise ExperimentError(
                ExperimentErrorCode.UNSUPPORTED_EXPERIMENT_TYPE,
                f"experiment type '{spec.experiment_type}' is not registered",
            )
        experiment = self._store.create_experiment(spec.title, spec.experiment_type)
        version = self._store.create_version(experiment["id"], spec)
        return {"experiment": experiment, "version": version}

    def parse_draft(self, spec: ExperimentSpec) -> dict[str, Any]:
        """Validate a draft spec (NL adapter output) WITHOUT creating anything.
        Returns the normalized draft for user confirmation."""
        if spec.experiment_type not in EXPERIMENT_TYPES:
            raise ExperimentError(
                ExperimentErrorCode.UNSUPPORTED_EXPERIMENT_TYPE,
                f"experiment type '{spec.experiment_type}' is not registered",
            )
        return {
            "draft": spec.model_dump(mode="json"),
            "valid": True,
            "spec_digest": spec.spec_digest(),
        }

    # -- versions -----------------------------------------------------------

    def freeze_new_version(
        self,
        experiment_id: str,
        spec: ExperimentSpec,
        parent_version_id: str | None = None,
    ) -> dict[str, Any]:
        if self._store.get_experiment(experiment_id) is None:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "experiment not found")
        return self._store.create_version(experiment_id, spec, parent_version_id)

    def get_version(self, version_id: str) -> dict[str, Any]:
        version = self._store.get_version(version_id)
        if not version:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "version not found")
        return version

    def list_versions(self, experiment_id: str) -> list[dict[str, Any]]:
        return self._store.list_versions(experiment_id)

    def load_spec(self, version_id: str) -> ExperimentSpec:
        spec = self._store.load_version_spec(version_id)
        if spec is None:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "version not found")
        return spec

    # -- predictions (Prediction Before Result, R2) --------------------------

    def add_prediction(
        self, version_id: str, payload: PredictionCreate | dict[str, Any]
    ) -> dict[str, Any]:
        if not isinstance(payload, PredictionCreate):
            payload = PredictionCreate.model_validate(payload)
        version = self.get_version(version_id)
        spec = self.load_spec(version_id)
        strategy_ids = {s.id for s in spec.strategies}
        if payload.strategy_id not in strategy_ids:
            raise ExperimentError(
                ExperimentErrorCode.INVALID_PARAMETER,
                f"unknown strategy '{payload.strategy_id}' for this version",
            )
        has_result = self._latest_result_for_version(version_id) is not None
        row, error = self._store.add_prediction(
            experiment_id=version["experiment_id"],
            version_id=version_id,
            strategy_id=payload.strategy_id,
            predicted_probability=payload.predicted_probability,
            confidence=payload.confidence,
            reasoning=payload.reasoning,
            has_result=has_result,
        )
        if error == "prediction_exists":
            raise ExperimentError(
                ExperimentErrorCode.PREDICTION_EXISTS,
                "a PRE_RESULT prediction already exists for this version/strategy; "
                "predictions cannot be overwritten",
            )
        return row

    def skip_prediction(self, version_id: str, strategy_id: str) -> dict[str, Any]:
        version = self.get_version(version_id)
        spec = self.load_spec(version_id)
        if strategy_id not in {s.id for s in spec.strategies}:
            raise ExperimentError(
                ExperimentErrorCode.INVALID_PARAMETER, f"unknown strategy '{strategy_id}'"
            )
        has_result = self._latest_result_for_version(version_id) is not None
        return self._store.record_skip(
            version["experiment_id"], version_id, strategy_id, has_result
        )

    def list_predictions(self, version_id: str) -> list[dict[str, Any]]:
        self.get_version(version_id)
        return self._store.list_predictions(version_id)

    def prediction_feedback(self, version_id: str, strategy_id: str) -> dict[str, Any]:
        """forecast_error metrics for the recorded prediction (P14)."""
        predictions = [
            p
            for p in self.list_predictions(version_id)
            if p["strategy_id"] == strategy_id and p["predicted_probability"] is not None
        ]
        if not predictions:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "no prediction recorded")
        prediction = predictions[0]
        result = self._latest_result_for_version(version_id)
        if not result:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "no result yet")
        envelope = ExperimentResultEnvelope.model_validate_json(result["result_json"])
        strategy_result = next(
            (s for s in envelope.strategies if s.strategy_id == strategy_id), None
        )
        if strategy_result is None:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "strategy result missing")
        analytical = strategy_result.analytical_probability
        predicted = prediction["predicted_probability"]
        return {
            "prediction": prediction,
            "analytical_probability": analytical,
            "simulated_probability": strategy_result.simulated_probability,
            "forecast_error": predicted - analytical,
            "absolute_error": abs(predicted - analytical),
            "error_in_percentage_points": (predicted - analytical) * 100.0,
            "result_digest": result["result_digest"],
        }

    # -- runs ----------------------------------------------------------------

    def create_run(
        self, version_id: str, idempotency_key: str | None = None, *, queued: bool = False
    ) -> dict[str, Any]:
        spec = self.load_spec(version_id)
        self.check_admission(spec)
        return self._store.create_run(
            version_id=version_id,
            seed=spec.parameters.seed,
            engine_name=ENGINE_NAME,
            engine_version=engine.ENGINE_VERSION,
            idempotency_key=idempotency_key,
            payload_digest=spec.spec_digest(),
            queued_units=spec.parameters.simulations * len(spec.strategies) if queued else 0,
        )

    def check_admission(
        self, spec: ExperimentSpec, budget: ExecutionBudget = DEFAULT_BUDGET
    ) -> None:
        """Server-side resource admission (A06, R09). The LLM cannot raise
        these limits; violations are rejected before any run is created."""
        params = spec.parameters
        work_units = params.attempts * params.simulations * len(spec.strategies)
        if (
            min(10_000_000, params.attempts * min(params.simulations, 50_000)) * 9
            > budget.max_memory_bytes
        ):
            raise ExperimentError(
                ExperimentErrorCode.RESOURCE_REJECTED, "draw matrix exceeds memory budget"
            )
        if params.attempts > budget.max_attempts:
            raise ExperimentError(
                ExperimentErrorCode.RESOURCE_REJECTED,
                f"attempts={params.attempts} exceeds admission limit {budget.max_attempts}",
            )
        if params.simulations > budget.max_simulations:
            raise ExperimentError(
                ExperimentErrorCode.RESOURCE_REJECTED,
                f"simulations={params.simulations} exceeds admission limit "
                f"{budget.max_simulations}",
            )
        if work_units > budget.max_work_units:
            raise ExperimentError(
                ExperimentErrorCode.RESOURCE_REJECTED,
                f"work units {work_units} exceed admission limit {budget.max_work_units}",
            )
        if budget.estimate_runtime_seconds(work_units) > budget.max_runtime_seconds:
            raise ExperimentError(
                ExperimentErrorCode.RESOURCE_REJECTED,
                f"estimated runtime exceeds the admission window ({budget.max_runtime_seconds}s)",
            )

    def execute_run(self, version_id: str, idempotency_key: str | None = None) -> RunOutcome:
        """Full synchronous run: create → RUNNING → engine → SUCCEEDED/FAILED.
        A failed engine call never leaves a fake success (R15, G33)."""
        spec = self.load_spec(version_id)
        try:
            run = self.create_run(version_id, idempotency_key)
        except IdempotencyConflict as exc:
            raise ExperimentError(
                ExperimentErrorCode.RUN_CONFLICT,
                str(exc),
            ) from exc
        if run.get("reused"):
            existing = self._result_if_succeeded(run["id"])
            if existing:
                return RunOutcome(
                    run["id"],
                    RunStatus.SUCCEEDED.value,
                    existing["envelope"],
                    existing["digest"],
                    True,
                )
            raise ExperimentError(ExperimentErrorCode.RUN_CONFLICT, "run already submitted")
        if not self._store.mark_running(run["id"]):
            self._store.fail_run(run["id"], "concurrency limit")
            raise ExperimentError(ExperimentErrorCode.RESOURCE_REJECTED, "concurrency limit")
        try:
            envelope = engine.run_experiment(spec)
            digest = self._store.complete_run(run["id"], envelope)
            return RunOutcome(
                run["id"], RunStatus.SUCCEEDED.value, envelope, digest, bool(run.get("reused"))
            )
        except ExperimentError:
            self._store.fail_run(run["id"], "engine rejected parameters")
            raise
        except Exception as exc:
            self._store.fail_run(run["id"], f"engine failed: {type(exc).__name__}: {exc}")
            raise ExperimentError(
                ExperimentErrorCode.ENGINE_FAILED,
                f"engine execution failed: {type(exc).__name__}",
            ) from exc

    def get_run(self, run_id: str) -> dict[str, Any]:
        run = self._store.get_run(run_id)
        if not run:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "run not found")
        return run

    def get_run_result(self, run_id: str) -> dict[str, Any]:
        self.get_run(run_id)
        result = self._store.get_result(run_id)
        if not result:
            raise ExperimentError(ExperimentErrorCode.NOT_FOUND, "no result for run")
        return result

    def list_runs(self, version_id: str) -> list[dict[str, Any]]:
        self.get_version(version_id)
        return self._store.list_runs(version_id)

    def compare_versions(self, version_ids: list[str]) -> dict[str, Any]:
        if len(version_ids) < 2:
            raise ExperimentError(
                ExperimentErrorCode.INVALID_PARAMETER, "compare needs >= 2 versions"
            )
        entries: list[dict[str, Any]] = []
        for vid in version_ids:
            spec = self.load_spec(vid)
            runs = self._store.list_runs(vid)
            succeeded = [r for r in runs if r["status"] == RunStatus.SUCCEEDED.value]
            latest = succeeded[0] if succeeded else None
            result = self._store.get_result(latest["id"]) if latest else None
            entries.append(
                {
                    "version_id": vid,
                    "version_number": self.get_version(vid)["version_number"],
                    "parameters": spec.parameters.model_dump(mode="json"),
                    "strategies": [s.id for s in spec.strategies],
                    "spec_digest": spec.spec_digest(),
                    "latest_run_id": latest["id"] if latest else None,
                    "result_summary": json.loads(result["result_json"])["strategies"]
                    if result
                    else None,
                    "result_digest": result["result_digest"] if result else None,
                }
            )
        return {"versions": entries}

    # -- export --------------------------------------------------------------

    def export_run(self, run_id: str, fmt: str = "json") -> dict[str, Any]:
        run = self.get_run(run_id)
        result = self.get_run_result(run_id)
        envelope = ExperimentResultEnvelope.model_validate_json(result["result_json"])
        version = self.get_version(run["experiment_version_id"])
        experiment = self._store.get_experiment(version["experiment_id"])
        predictions = self._store.list_predictions(version["id"])
        return {
            "finding": self._build_finding(
                experiment, version, run, envelope, predictions, result["result_digest"]
            ),
            "raw": envelope.model_dump(mode="json"),
        }

    # -- internal ------------------------------------------------------------

    def _latest_result_for_version(self, version_id: str) -> dict[str, Any] | None:
        for run in self._store.list_runs(version_id):
            if run["status"] == RunStatus.SUCCEEDED.value:
                result = self._store.get_result(run["id"])
                if result:
                    return result
        return None

    def _result_if_succeeded(self, run_id: str) -> dict[str, Any] | None:
        run = self._store.get_run(run_id)
        if run and run["status"] == RunStatus.SUCCEEDED.value:
            result = self._store.get_result(run_id)
            if result:
                return {
                    "envelope": ExperimentResultEnvelope.model_validate_json(result["result_json"]),
                    "digest": result["result_digest"],
                }
        return None

    @staticmethod
    def _build_finding(
        experiment: dict[str, Any] | None,
        version: dict[str, Any],
        run: dict[str, Any],
        envelope: ExperimentResultEnvelope,
        predictions: list[dict[str, Any]],
        result_digest: str,
    ) -> dict[str, Any]:
        spec = ExperimentSpec.model_validate_json(version["spec_json"])
        strategy_rows = []
        for s in envelope.strategies:
            pred = next(
                (
                    p
                    for p in predictions
                    if p["strategy_id"] == s.strategy_id and p["predicted_probability"] is not None
                ),
                None,
            )
            strategy_rows.append(
                {
                    "strategy_id": s.strategy_id,
                    "analytical": s.analytical_probability,
                    "simulated": s.simulated_probability,
                    "confidence_interval": [s.ci95_low, s.ci95_high],
                    "prediction": {
                        "predicted_probability": pred["predicted_probability"] if pred else None,
                        "confidence": pred["confidence"] if pred else None,
                        "reasoning": pred["reasoning"] if pred else None,
                        "timing": pred["prediction_timing"] if pred else "NONE",
                        "forecast_error_pp": (
                            pred["predicted_probability"] - s.analytical_probability
                        )
                        * 100.0
                        if pred
                        else None,
                    },
                    "evidence": {
                        "evidence_type": "SIMULATION" if s.simulations else "ANALYTICAL",
                        "spec_digest": version["spec_digest"],
                        "result_digest": s.result_digest,
                    },
                }
            )
        fixed = next((s for s in envelope.strategies if s.strategy.learning_increment == 0.0), None)
        cognitive = {
            "original_belief": "单次成功率1%，尝试100次应该接近必然成功",
            "experiment_finding": (
                f"在独立且固定概率的假设下，尝试 {spec.parameters.attempts} 次"
                f"至少成功一次的概率约为 {fixed.analytical_probability:.1%}"
                if fixed
                else None
            ),
            "probable_error_source": "混淆了期望成功次数与至少成功一次的概率",
            "cognitive_revision_proposal": ("期望成功次数为1并不意味着至少成功一次的概率接近100%"),
            "applicable_boundary": "独立重复试验、固定成功率",
            "status": "CANDIDATE",  # 认知修正是候选建议，需用户确认 (§18.1)
            "follow_up_questions": [
                "当失败产生学习反馈时，概率如何变化？",
                "当尝试之间存在相关性时，独立试验公式是否仍然适用？",
                "当每次尝试存在成本时，最优尝试次数如何确定？",
            ],
        }
        return {
            "experiment_id": version["experiment_id"],
            "version_id": version["id"],
            "run_id": run["id"],
            "question": spec.question,
            "hypothesis": spec.hypothesis,
            "model": {
                "type": spec.experiment_type,
                "assumptions": spec.assumptions,
                "limitations": [
                    "学习率是人为设置的参数，不是已被现实验证的规律",
                    "模拟结果不可直接升级为现实因果结论 (R7)",
                    "证据类型为 ANALYTICAL+SIMULATION，非 EMPIRICAL_REAL_WORLD_VALIDATION",
                ],
            },
            "parameters": spec.parameters.model_dump(mode="json"),
            "results": strategy_rows,
            "evidence": {
                "evidence_type": "SIMULATION",
                "spec_digest": version["spec_digest"],
                "result_digest": result_digest,
            },
            "reproducibility": {
                "engine": envelope.engine_name,
                "engine_version": envelope.engine_version,
                "execution_backend": run.get("execution_backend", ""),
                "seed": spec.parameters.seed,
                "rng_algorithm": envelope.strategies[0].rng_algorithm
                if envelope.strategies
                else "",
                "python_version": envelope.python_version,
                "numpy_version": envelope.numpy_version,
                "started_at": run.get("started_at"),
                "completed_at": run.get("completed_at"),
            },
            "cognitive_revision_proposal": cognitive,
        }


_service: ExperimentService | None = None


def get_experiment_service() -> ExperimentService:
    global _service
    if _service is None:
        _service = ExperimentService()
    return _service

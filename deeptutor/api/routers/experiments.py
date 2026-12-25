"""Experiment Lab REST API.

Server-side authority (R9): all validation, version freezing, prediction
ordering, run state and results are owned here. The client can never upload
a fake result or flip a run status. Errors carry stable machine-readable
``error_code`` values; no filesystem paths or secrets leak in responses.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from deeptutor.experiments.models import ExperimentErrorCode, ExperimentSpec
from deeptutor.experiments.nl_adapter import adapt_deterministic, adapt_llm_async
from deeptutor.experiments.service import ExperimentError, get_experiment_service

router = APIRouter()


def _error_status(code: str) -> int:
    return {
        ExperimentErrorCode.NOT_FOUND.value: 404,
        ExperimentErrorCode.VERSION_FROZEN.value: 409,
        ExperimentErrorCode.PREDICTION_EXISTS.value: 409,
        ExperimentErrorCode.RUN_CONFLICT.value: 409,
        ExperimentErrorCode.UNSUPPORTED_EXPERIMENT_TYPE.value: 422,
        ExperimentErrorCode.UNSUPPORTED_ENGINE.value: 422,
        ExperimentErrorCode.INVALID_PARAMETER.value: 422,
        ExperimentErrorCode.INVALID_SPEC.value: 422,
        ExperimentErrorCode.RESOURCE_REJECTED.value: 413,
        ExperimentErrorCode.ENGINE_FAILED.value: 500,
    }.get(code, 400)


def _http_from_domain(exc: ExperimentError) -> HTTPException:
    return HTTPException(
        status_code=_error_status(exc.error_code),
        detail={"error_code": exc.error_code, "message": exc.message},
    )


# -- request/response models -------------------------------------------------


class SpecPayload(BaseModel):
    spec: ExperimentSpec


class VersionCreateRequest(BaseModel):
    spec: ExperimentSpec
    parent_version_id: str | None = None


class PredictionRequest(BaseModel):
    strategy_id: str = Field(min_length=1, max_length=64)
    predicted_probability: float = Field(ge=0.0, le=1.0)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    reasoning: str = Field(default="", max_length=4000)


class SkipPredictionRequest(BaseModel):
    strategy_id: str = Field(min_length=1, max_length=64)


class RunCreateRequest(BaseModel):
    idempotency_key: str | None = Field(default=None, max_length=128)


class ParseRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    use_llm: bool = False
    current_spec: ExperimentSpec | None = None


class CompareRequest(BaseModel):
    version_ids: list[str] = Field(min_length=2, max_length=10)


# -- NL parsing ----------------------------------------------------------------


@router.post("/experiments/parse")
async def parse_experiment(request: ParseRequest) -> dict[str, Any]:
    """NL → draft ExperimentSpec (draft only; nothing is persisted until the
    user confirms via POST /experiments)."""
    if request.use_llm:
        try:
            return await adapt_llm_async(request.text, request.current_spec)
        except Exception as exc:
            # No silent fallback to a fake "LLM pass" (R8): report and offer
            # the deterministic adapter as an explicitly-labeled alternative.
            return {
                "action": "CLARIFICATION_REQUIRED",
                "reason": f"LLM 不可用（{type(exc).__name__}）；"
                          "可改用确定性适配器（use_llm=false）",
                "mode": "REAL_LLM",
                "llm_error": type(exc).__name__,
            }
    return adapt_deterministic(request.text, request.current_spec)


# -- experiments ---------------------------------------------------------------


@router.post("/experiments")
def create_experiment(payload: SpecPayload) -> dict[str, Any]:
    service = get_experiment_service()
    try:
        return service.create_experiment(payload.spec)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiments")
def list_experiments() -> dict[str, Any]:
    return {"experiments": get_experiment_service()._store.list_experiments()}


@router.get("/experiments/{experiment_id}")
def get_experiment(experiment_id: str) -> dict[str, Any]:
    experiment = get_experiment_service()._store.get_experiment(experiment_id)
    if not experiment:
        raise HTTPException(status_code=404, detail={
            "error_code": "not_found", "message": "experiment not found"})
    return experiment


# -- versions ------------------------------------------------------------------


@router.post("/experiments/{experiment_id}/versions")
def create_version(experiment_id: str, payload: VersionCreateRequest) -> dict[str, Any]:
    service = get_experiment_service()
    try:
        version = service.freeze_new_version(
            experiment_id, payload.spec, payload.parent_version_id)
        # An experiment created via create_version needs a parent record; the
        # service enforces existence.
        return version
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiments/{experiment_id}/versions")
def list_versions(experiment_id: str) -> dict[str, Any]:
    service = get_experiment_service()
    try:
        return {"versions": service.list_versions(experiment_id)}
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-versions/{version_id}")
def get_version(version_id: str) -> dict[str, Any]:
    try:
        return get_experiment_service().get_version(version_id)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


# -- predictions (Prediction Before Result) ------------------------------------


@router.post("/experiment-versions/{version_id}/predictions")
def add_prediction(version_id: str, payload: PredictionRequest) -> dict[str, Any]:
    service = get_experiment_service()
    try:
        return service.add_prediction(version_id, _to_prediction(payload))
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.post("/experiment-versions/{version_id}/predictions/skip")
def skip_prediction(version_id: str, payload: SkipPredictionRequest) -> dict[str, Any]:
    try:
        return get_experiment_service().skip_prediction(version_id, payload.strategy_id)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-versions/{version_id}/predictions")
def list_predictions(version_id: str) -> dict[str, Any]:
    try:
        return {"predictions": get_experiment_service().list_predictions(version_id)}
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-versions/{version_id}/predictions/{strategy_id}/feedback")
def prediction_feedback(version_id: str, strategy_id: str) -> dict[str, Any]:
    try:
        return get_experiment_service().prediction_feedback(version_id, strategy_id)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


# -- runs ----------------------------------------------------------------------


@router.post("/experiment-versions/{version_id}/runs")
def create_and_execute_run(version_id: str, payload: RunCreateRequest) -> dict[str, Any]:
    """Create and synchronously execute a run through the trusted engine.
    Failures are recorded FAILED; a fake success can never be uploaded."""
    service = get_experiment_service()
    try:
        outcome = service.execute_run(version_id, payload.idempotency_key)
        return {
            "run_id": outcome.run_id,
            "status": outcome.status,
            "result": outcome.result.model_dump(mode="json") if outcome.result else None,
            "result_digest": outcome.result_digest,
            "reused": outcome.reused,
        }
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    try:
        return get_experiment_service().get_run(run_id)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-runs/{run_id}/result")
def get_run_result(run_id: str) -> dict[str, Any]:
    try:
        result = get_experiment_service().get_run_result(run_id)
        return json.loads(result["result_json"]) | {
            "result_digest": result["result_digest"],
            "created_at": result["created_at"],
        }
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-versions/{version_id}/runs")
def list_runs(version_id: str) -> dict[str, Any]:
    try:
        return {"runs": get_experiment_service().list_runs(version_id)}
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


# -- compare & export ----------------------------------------------------------


@router.post("/experiments/compare")
def compare_versions(payload: CompareRequest) -> dict[str, Any]:
    try:
        return get_experiment_service().compare_versions(payload.version_ids)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


@router.get("/experiment-runs/{run_id}/export")
def export_run(run_id: str, format: str = "json") -> dict[str, Any]:
    try:
        return get_experiment_service().export_run(run_id, format)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc


def _to_prediction(payload: PredictionRequest):
    from deeptutor.experiments.models import PredictionCreate

    return PredictionCreate(
        strategy_id=payload.strategy_id,
        predicted_probability=payload.predicted_probability,
        confidence=payload.confidence,
        reasoning=payload.reasoning,
    )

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
from deeptutor.experiments.semantic_session import SemanticSession, enabled, view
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


# -- versions ------------------------------------------------------------------


@router.post("/experiments/{experiment_id}/versions")
def create_version(experiment_id: str, payload: VersionCreateRequest) -> dict[str, Any]:
    service = get_experiment_service()
    try:
        version = service.freeze_new_version(experiment_id, payload.spec, payload.parent_version_id)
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
        predicted = {p["strategy_id"] for p in service.list_predictions(version_id)}
        if any(s.id not in predicted for s in service.load_spec(version_id).strategies):
            raise HTTPException(409, "请先预测或明确跳过")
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
        run = get_experiment_service().get_run(run_id)
        run.pop("claim_token", None)
        return run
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
        runs = get_experiment_service().list_runs(version_id)
        for run in runs:
            run.pop("claim_token", None)
        return {"runs": runs}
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


# ---------------------------------------------------------------------------
# Draft lifecycle (S0.2B B08, R18) — session-scoped, revisioned, separate
# from frozen versions. Confirm() is the only path into a formal version.
# ---------------------------------------------------------------------------


class DraftMessageRequest(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    use_llm: bool = False
    session_id: str = Field(min_length=1, max_length=128)
    expect_revision: int | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=128)


class DraftConfirmRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    expect_revision: int = Field(ge=1)


@router.post("/experiments/drafts/message")
async def draft_message(payload: DraftMessageRequest) -> dict[str, Any]:
    """One understanding turn: NL → intent → draft update (or clarification)."""
    from deeptutor.experiments.drafts import DraftManager, DraftTerminalError, StaleDraftRevision
    from deeptutor.experiments.nl_pipeline import UnderstandingPipeline
    from deeptutor.experiments.store import get_experiment_store

    if enabled():
        manager = SemanticSession(get_experiment_store())
        try:
            return await manager.message(
                payload.session_id,
                payload.text,
                payload.request_id,
                payload.expect_revision,
                payload.use_llm,
            )
        except StaleDraftRevision as exc:
            raise HTTPException(409, "STALE_PROPOSAL") from exc
        except ValueError as exc:
            feedback = {
                "REFERENCE_REQUIRED": "请指定本会话内唯一的已确认版本，例如 V1。",
                "STALE_CLARIFICATION": "澄清已失效，请重新说明。",
                "NO_CHANGE": "请说明想修改的参数。",
                "INVALID_INPUT": "参数超出范围，请核对数值和单位。",
                "RESOURCE_REJECTED": "计算量超过当前预算。",
                "UNAUTHORIZED": "无法执行此操作。请使用正式确认和运行流程。",
                "UNSUPPORTED_MODEL": "当前仅支持独立重复尝试和失败后的固定百分点增长。",
            }
            raise HTTPException(
                422, feedback.get(str(exc), "无法验证本轮建议，未修改草稿。")
            ) from exc
    drafts = DraftManager(get_experiment_store())
    current = drafts.latest_session_draft(payload.session_id)
    if payload.expect_revision is not None and payload.expect_revision != (
        current["revision"] if current else 0
    ):
        raise HTTPException(409, "草稿已更新，请刷新")
    pipeline = UnderstandingPipeline(drafts)
    try:
        outcome = await pipeline.handle_message(
            payload.session_id, payload.text, use_llm=payload.use_llm
        )
    except (StaleDraftRevision, DraftTerminalError) as exc:
        raise HTTPException(
            status_code=409, detail={"error_code": "stale_revision", "message": str(exc)}
        ) from exc
    draft = outcome.get("draft")
    if draft is None:
        return {"action": outcome["action"], "message": outcome.get("message"), "draft": None}
    return {
        "action": outcome["action"],
        "model_match": outcome.get("model_match"),
        "message": outcome.get("message"),
        "draft": {
            "draft_id": draft["draft_id"],
            "revision": draft["revision"],
            "status": draft["status"],
            "spec": draft["spec"].model_dump(mode="json"),
            "provenance": draft["provenance"],
            "pending_questions": draft["pending_questions"],
            "experiment_id": draft["experiment_id"],
        },
    }


@router.get("/experiments/drafts")
def list_drafts(session_id: str) -> dict[str, Any]:
    from deeptutor.experiments.drafts import DraftManager
    from deeptutor.experiments.store import get_experiment_store

    if enabled():
        state = SemanticSession(get_experiment_store()).read(session_id)
        active = view(state)
        return {
            "semantic": True,
            "revision": state.get("revision", 0),
            "drafts": [active] if active and not state["confirmed"] else [],
        }
    drafts = DraftManager(get_experiment_store())
    rows = drafts.list_drafts(session_id)
    return {
        "drafts": [
            {
                "draft_id": d["draft_id"],
                "revision": d["revision"],
                "status": d["status"],
                "pending_questions": d["pending_questions"],
                "spec": d["spec"].model_dump(mode="json"),
                "provenance": d["provenance"],
            }
            for d in rows
        ]
    }


@router.get("/experiments/drafts/{draft_id}")
def get_draft(draft_id: str, session_id: str) -> dict[str, Any]:
    from deeptutor.experiments.drafts import DraftManager
    from deeptutor.experiments.store import get_experiment_store

    if enabled():
        state = SemanticSession(get_experiment_store()).read(session_id)
        if state.get("draft_id") != draft_id or not view(state):
            raise HTTPException(404, "未找到草稿")
        return view(state)
    draft = DraftManager(get_experiment_store()).get_draft(draft_id)
    if not draft or draft["session_id"] != session_id:
        raise HTTPException(
            status_code=404, detail={"error_code": "not_found", "message": "draft not found"}
        )
    return {
        "draft_id": draft["draft_id"],
        "revision": draft["revision"],
        "status": draft["status"],
        "spec": draft["spec"].model_dump(mode="json"),
        "provenance": draft["provenance"],
        "pending_questions": draft["pending_questions"],
        "experiment_id": draft["experiment_id"],
    }


@router.post("/experiments/drafts/{draft_id}/confirm")
def confirm_draft(draft_id: str, payload: DraftConfirmRequest) -> dict[str, Any]:
    from deeptutor.experiments.drafts import DraftManager, StaleDraftRevision
    from deeptutor.experiments.store import get_experiment_store

    try:
        if enabled():
            return SemanticSession(get_experiment_store()).close(
                payload.session_id, draft_id, payload.expect_revision, True
            )
        return DraftManager(get_experiment_store()).confirm(
            draft_id, payload.session_id, payload.expect_revision
        )
    except KeyError as exc:
        raise HTTPException(404, "未找到草稿") from exc
    except StaleDraftRevision as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/experiments/drafts/{draft_id}/cancel")
def cancel_draft(draft_id: str, payload: DraftConfirmRequest) -> dict[str, Any]:
    from deeptutor.experiments.drafts import (
        DraftManager,
        DraftStatus,
        DraftTerminalError,
        StaleDraftRevision,
    )
    from deeptutor.experiments.store import get_experiment_store

    if enabled():
        try:
            return SemanticSession(get_experiment_store()).close(
                payload.session_id, draft_id, payload.expect_revision, False
            )
        except KeyError as exc:
            raise HTTPException(404, "未找到草稿") from exc
        except StaleDraftRevision as exc:
            raise HTTPException(409, "STALE_PROPOSAL") from exc
    manager = DraftManager(get_experiment_store())
    draft = manager.get_draft(draft_id)
    if not draft or draft["session_id"] != payload.session_id:
        raise HTTPException(404, "未找到草稿")
    try:
        manager.update_draft(
            draft_id, status=DraftStatus.CANCELLED, expect_revision=payload.expect_revision
        )
    except (DraftTerminalError, StaleDraftRevision) as exc:
        raise HTTPException(409, "草稿已变化") from exc
    return {"draft_id": draft_id, "status": "CANCELLED"}


@router.get("/experiments/{experiment_id}")
def get_experiment(experiment_id: str) -> dict[str, Any]:
    experiment = get_experiment_service()._store.get_experiment(experiment_id)
    if not experiment:
        raise HTTPException(
            status_code=404, detail={"error_code": "not_found", "message": "experiment not found"}
        )
    return experiment


class DraftForkRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    version_id: str = Field(min_length=1, max_length=128)


@router.post("/experiments/drafts/fork")
def fork_draft(payload: DraftForkRequest) -> dict[str, Any]:
    from deeptutor.experiments.drafts import DraftManager

    service = get_experiment_service()
    if enabled():
        raise HTTPException(409, "请在对话中明确指定本会话内的版本号")
    manager = DraftManager(service._store)
    if manager.latest_session_draft(payload.session_id):
        raise HTTPException(409, "请先确认或取消当前草稿")
    try:
        spec = service.load_spec(payload.version_id)
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc
    keys = list(spec.parameters.model_dump())
    if any(s.id == "learning" for s in spec.strategies):
        keys.extend(["learning_increment", "probability_cap"])
    draft = manager.create_draft(
        payload.session_id,
        spec,
        parent_version_id=payload.version_id,
        provenance={key: "CONTEXT_INHERITED" for key in keys},
    )
    return {"draft": draft}


@router.post("/experiment-versions/{version_id}/queue", status_code=202)
def enqueue(version_id: str, payload: RunCreateRequest) -> dict[str, Any]:
    from deeptutor.experiments.store import IdempotencyConflict, RunStateError

    service = get_experiment_service()
    try:
        spec = service.load_spec(version_id)
        predicted = {p["strategy_id"] for p in service.list_predictions(version_id)}
        if any(s.id not in predicted for s in spec.strategies):
            raise HTTPException(409, "请先预测或明确跳过")
        run = service.create_run(version_id, payload.idempotency_key, queued=True)
        return {"run_id": run["id"], "status": run["status"], "reused": run["reused"]}
    except ExperimentError as exc:
        raise _http_from_domain(exc) from exc
    except IdempotencyConflict as exc:
        raise HTTPException(409, "重复请求与已有任务冲突") from exc
    except RunStateError as exc:
        raise HTTPException(429, "队列已满") from exc


@router.get("/experiment-runs/{run_id}/events")
def events(run_id: str, after: int = 0) -> dict[str, Any]:
    store = get_experiment_service()._store
    with store._lock:
        rows = store._conn.execute(
            "SELECT * FROM experiment_events WHERE run_id=? AND sequence>? ORDER BY sequence LIMIT 200",
            (run_id, after),
        ).fetchall()
    return {
        "events": [
            dict(
                row,
                progress=row["completed_units"] / max(1, row["total_units"]),
                message=row["event_type"],
            )
            for row in rows
        ]
    }


@router.post("/experiment-runs/{run_id}/cancel")
def cancel_run(run_id: str) -> dict[str, Any]:
    from deeptutor.experiments.worker import cancel

    store = get_experiment_service()._store
    run = store.get_run(run_id)
    if not run or run["execution_backend"] != "trusted_engine_worker":
        raise HTTPException(404, "未找到异步任务")
    return {"status": cancel(store, run_id)["status"]}

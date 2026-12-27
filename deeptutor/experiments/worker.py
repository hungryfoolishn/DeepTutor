"""Single-host trusted worker. Run python -m deeptutor.experiments.worker."""

from datetime import datetime, timedelta, timezone
import os
import time
import uuid

from deeptutor.experiments.engine import run_experiment
from deeptutor.experiments.models import DEFAULT_BUDGET, RunStatus
from deeptutor.experiments.service import ExperimentService
from deeptutor.experiments.store import RunStateError, _utcnow


def recover(store):
    cutoff = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
    with store._lock, store._conn:
        return store._conn.execute(
            """UPDATE experiment_runs SET status='INTERRUPTED',
          completed_at=?,error='worker heartbeat expired' WHERE status IN ('RUNNING','CANCEL_REQUESTED')
          AND worker_id IS NOT NULL AND heartbeat_at < ?""",
            (_utcnow(), cutoff),
        ).rowcount


def claim(store):
    with store._lock, store._conn:
        store._conn.execute("BEGIN IMMEDIATE")
        count = store._conn.execute(
            "SELECT count(*) FROM experiment_runs WHERE status IN ('RUNNING','CANCEL_REQUESTED')"
        ).fetchone()[0]
        if count >= DEFAULT_BUDGET.max_concurrent_runs:
            return None
        now = _utcnow()
        row = store._conn.execute(
            """UPDATE experiment_runs SET status='RUNNING',started_at=?,claimed_at=?,
            heartbeat_at=?,worker_id=?,claim_token=? WHERE id=(SELECT id FROM experiment_runs
            WHERE status='QUEUED' ORDER BY rowid LIMIT 1) RETURNING *""",
            (now, now, now, str(os.getpid()), uuid.uuid4().hex),
        ).fetchone()
        return dict(row) if row else None


def cancel(store, rid):
    if not store.transition(rid, RunStatus.CANCELLED, (RunStatus.QUEUED,)):
        store.transition(rid, RunStatus.CANCEL_REQUESTED, (RunStatus.RUNNING,))
    return store.get_run(rid)


def work_once(service, timeout=DEFAULT_BUDGET.max_runtime_seconds):
    store = service._store
    row = claim(store)
    if not row:
        return False
    start = time.monotonic()
    rid, token = row["id"], row["claim_token"]

    def progress(done):
        if time.monotonic() - start > timeout:
            raise TimeoutError
        with store._lock, store._conn:
            if not store._conn.execute(
                """UPDATE experiment_runs SET completed_units=?,heartbeat_at=?
                WHERE id=? AND claim_token=? AND status='RUNNING' AND completed_units<=?""",
                (done, _utcnow(), rid, token, done),
            ).rowcount:
                raise RunStateError("stopped")

    try:
        spec = service.load_spec(row["experiment_version_id"])
        service.check_admission(spec)
        if spec.spec_digest() != row["payload_digest"]:
            raise ValueError("payload changed")
        result = run_experiment(spec, progress=progress)
        progress(row["total_units"])
        store.complete_run(rid, result, token=token)
    except Exception as exc:
        store.fail_run(
            rid,
            type(exc).__name__,
            RunStatus.TIMEOUT if isinstance(exc, TimeoutError) else RunStatus.FAILED,
        )
        store.transition(rid, RunStatus.CANCELLED, (RunStatus.CANCEL_REQUESTED,))
    return True


if __name__ == "__main__":
    service = ExperimentService()
    while True:
        recover(service._store)
        if not work_once(service):
            time.sleep(0.5)

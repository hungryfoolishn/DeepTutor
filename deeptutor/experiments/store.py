"""Experiment Store — the fact source of record for experiments (S0.1).

An independent SQLite database under the runtime home
(``data/user/experiments/experiments.db``), separate from chat_history.db so
the experiment domain owns its schema and transactions without touching the
session store. WAL mode; INSERT-only version semantics (R4); server-side
authority (R9). The optional owner_id column follows the existing single-user
runtime home boundary and is reserved for future multi-user scoping.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any
import uuid

from deeptutor.experiments.models import (
    ExperimentResultEnvelope,
    ExperimentSpec,
    PredictionTiming,
    RunStatus,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    title TEXT NOT NULL,
    experiment_type TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS experiment_versions (
    id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES experiments(id),
    version_number INTEGER NOT NULL,
    parent_version_id TEXT,
    spec_json TEXT NOT NULL,
    spec_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (experiment_id, version_number)
);

CREATE TABLE IF NOT EXISTS experiment_runs (
    id TEXT PRIMARY KEY,
    experiment_version_id TEXT NOT NULL REFERENCES experiment_versions(id),
    status TEXT NOT NULL,
    seed INTEGER NOT NULL,
    engine_name TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    execution_backend TEXT NOT NULL DEFAULT 'trusted_engine_inprocess',
    idempotency_key TEXT,
    payload_digest TEXT NOT NULL DEFAULT '',
    worker_id TEXT,
    claim_token TEXT,
    claimed_at TEXT,
    heartbeat_at TEXT,
    lease_expires_at TEXT,
    error TEXT NOT NULL DEFAULT '',
    started_at TEXT,
    completed_at TEXT,
    UNIQUE (experiment_version_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_runs_by_key ON experiment_runs(idempotency_key);

CREATE TABLE IF NOT EXISTS experiment_results (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES experiment_runs(id),
    result_json TEXT NOT NULL,
    result_digest TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (run_id)
);

CREATE TABLE IF NOT EXISTS predictions (
    prediction_id TEXT PRIMARY KEY,
    experiment_id TEXT NOT NULL REFERENCES experiments(id),
    version_id TEXT NOT NULL REFERENCES experiment_versions(id),
    strategy_id TEXT NOT NULL,
    predicted_probability REAL,
    confidence REAL,
    reasoning TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    prediction_timing TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_versions_by_experiment
    ON experiment_versions(experiment_id, version_number);
CREATE INDEX IF NOT EXISTS idx_runs_by_version
    ON experiment_runs(experiment_version_id, started_at);
CREATE INDEX IF NOT EXISTS idx_predictions_by_version
    ON predictions(version_id);
"""


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class IdempotencyConflict(Exception):
    """An idempotency key was reused with a different payload."""


class RunStateError(Exception):
    """An illegal run-state transition was attempted."""


def _digest_result(envelope: ExperimentResultEnvelope) -> str:
    """Digest over the scientific summary only — timestamps/run ids excluded."""
    import hashlib

    payload = {
        "parameters": envelope.parameters.model_dump(mode="json"),
        "engine": envelope.engine_name,
        "engine_version": envelope.engine_version,
        "strategies": [
            {
                "strategy_id": s.strategy_id,
                "analytical": s.analytical_probability,
                "simulated": s.simulated_probability,
                "success_count": s.success_count,
                "seed": s.seed,
                "digest": s.result_digest,
            }
            for s in envelope.strategies
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


class ExperimentStore:
    """Thread-safe SQLite-backed experiment fact store."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            from deeptutor.services.path_service import get_path_service

            db_path = Path(get_path_service().get_user_root()) / "experiments" / "experiments.db"
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._migrate()

    def _migrate(self) -> None:
        """Non-destructive additive migration for pre-S0.2 databases
        (S0.1 → S0.2). New columns get backward-compatible defaults; existing
        rows and results are never rewritten. Idempotent on re-run."""
        self._conn.execute("BEGIN IMMEDIATE")
        existing = {r[1] for r in self._conn.execute("PRAGMA table_info(experiment_runs)")}
        additions = {
            "completed_units": "INTEGER DEFAULT 0",
            "total_units": "INTEGER DEFAULT 0",
            "payload_digest": "TEXT NOT NULL DEFAULT ''",
            "worker_id": "TEXT",
            "claim_token": "TEXT",
            "claimed_at": "TEXT",
            "heartbeat_at": "TEXT",
            "lease_expires_at": "TEXT",
        }
        for column, ddl in additions.items():
            if column not in existing:
                self._conn.execute(f"ALTER TABLE experiment_runs ADD COLUMN {column} {ddl}")
        self._conn.executescript("""
        CREATE TABLE IF NOT EXISTS experiment_events(
          event_id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
          sequence INTEGER NOT NULL, event_type TEXT NOT NULL, created_at TEXT NOT NULL,
          completed_units INTEGER, total_units INTEGER, UNIQUE(run_id,sequence));
        CREATE TRIGGER IF NOT EXISTS experiment_events_update AFTER UPDATE OF status,completed_units ON experiment_runs
        WHEN NEW.status != OLD.status OR NEW.completed_units > OLD.completed_units
        BEGIN
          INSERT INTO experiment_events(run_id,sequence,event_type,created_at,completed_units,total_units)
          VALUES(NEW.id,(SELECT COALESCE(MAX(sequence),0)+1 FROM experiment_events WHERE run_id=NEW.id),
          CASE WHEN OLD.status=NEW.status THEN 'PROGRESS' ELSE NEW.status END,
          strftime('%Y-%m-%dT%H:%M:%fZ','now'),NEW.completed_units,NEW.total_units);
        END;
        """)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # -- experiments --------------------------------------------------------

    def create_experiment(
        self, title: str, experiment_type: str, owner_id: str = "local", *, commit: bool = True
    ) -> dict[str, Any]:
        row = {
            "id": f"exp_{uuid.uuid4().hex[:12]}",
            "owner_id": owner_id,
            "title": title,
            "experiment_type": experiment_type,
            "created_at": _utcnow(),
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO experiments (id, owner_id, title, experiment_type, created_at) "
                "VALUES (:id, :owner_id, :title, :experiment_type, :created_at)",
                row,
            )
            if commit:
                self._conn.commit()
        return row

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM experiments WHERE id = ?", (experiment_id,))
            row = cur.fetchone()
        return dict(row) if row else None

    def list_experiments(self, owner_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if owner_id:
                cur = self._conn.execute(
                    "SELECT * FROM experiments WHERE owner_id = ? ORDER BY created_at DESC",
                    (owner_id,),
                )
            else:
                cur = self._conn.execute("SELECT * FROM experiments ORDER BY created_at DESC")
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    # -- versions (immutable, INSERT-only) ----------------------------------

    def create_version(
        self,
        experiment_id: str,
        spec: ExperimentSpec,
        parent_version_id: str | None = None,
        *,
        commit: bool = True,
    ) -> dict[str, Any]:
        """Freeze a new immutable version. Reused specs (same digest as the
        latest version) return that version instead of duplicating it."""
        digest = spec.spec_digest()
        with self._lock:
            latest = self._conn.execute(
                "SELECT id, spec_digest FROM experiment_versions "
                "WHERE experiment_id = ? ORDER BY version_number DESC LIMIT 1",
                (experiment_id,),
            ).fetchone()
            if latest and latest["spec_digest"] == digest:
                return dict(latest) | {"reused": True}
            next_number = 1
            if latest:
                row = self._conn.execute(
                    "SELECT version_number FROM experiment_versions WHERE id = ?",
                    (latest["id"],),
                ).fetchone()
                next_number = int(row["version_number"]) + 1
            row = {
                "id": f"ver_{uuid.uuid4().hex[:12]}",
                "experiment_id": experiment_id,
                "version_number": next_number,
                "parent_version_id": parent_version_id,
                "spec_json": spec.model_dump_json(),
                "spec_digest": digest,
                "created_at": _utcnow(),
            }
            self._conn.execute(
                "INSERT INTO experiment_versions "
                "(id, experiment_id, version_number, parent_version_id, spec_json, "
                " spec_digest, created_at) VALUES "
                "(:id, :experiment_id, :version_number, :parent_version_id, :spec_json, "
                " :spec_digest, :created_at)",
                row,
            )
            if commit:
                self._conn.commit()
        row["reused"] = False
        return row

    def get_version(self, version_id: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM experiment_versions WHERE id = ?", (version_id,)
            )
            row = cur.fetchone()
        return dict(row) if row else None

    def list_versions(self, experiment_id: str) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, experiment_id, version_number, parent_version_id, spec_digest, "
                "created_at FROM experiment_versions WHERE experiment_id = ? "
                "ORDER BY version_number",
                (experiment_id,),
            )
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def load_version_spec(self, version_id: str) -> ExperimentSpec | None:
        row = self.get_version(version_id)
        if not row:
            return None
        return ExperimentSpec.model_validate_json(row["spec_json"])

    # -- runs ----------------------------------------------------------------

    def create_run(
        self,
        version_id: str,
        seed: int,
        engine_name: str,
        engine_version: str,
        idempotency_key: str | None = None,
        payload_digest: str = "",
        queued_units: int = 0,
    ) -> dict[str, Any]:
        """Create a CREATED run.

        Idempotency semantics (A05):
        - Same key + same version (same payload) → reuse that run (G34).
        - Same key + different version (different payload) → explicit
          RUN_CONFLICT; never reuse a result computed from other parameters.
        """
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            return self._insert_run(
                version_id,
                seed,
                engine_name,
                engine_version,
                idempotency_key,
                payload_digest,
                queued_units,
            )

    def _insert_run(
        self,
        version_id,
        seed,
        engine_name,
        engine_version,
        idempotency_key,
        payload_digest,
        queued_units,
    ):
        if idempotency_key:
            existing = self._conn.execute(
                "SELECT * FROM experiment_runs WHERE experiment_version_id = ? "
                "AND idempotency_key = ?",
                (version_id, idempotency_key),
            ).fetchone()
            if existing:
                # Same key → same run, whatever its state: a duplicate submit
                # never creates a second execution (G34).
                return dict(existing) | {"reused": True}
            with self._lock:
                cross = self._conn.execute(
                    "SELECT experiment_version_id FROM experiment_runs "
                    "WHERE idempotency_key = ? AND experiment_version_id != ?",
                    (idempotency_key, version_id),
                ).fetchone()
                if cross:
                    raise IdempotencyConflict(
                        f"idempotency key already bound to version "
                        f"{cross['experiment_version_id']} with different payload"
                    )
        row = {
            "id": f"run_{uuid.uuid4().hex[:12]}",
            "experiment_version_id": version_id,
            "status": RunStatus.CREATED.value,
            "seed": seed,
            "engine_name": engine_name,
            "engine_version": engine_version,
            "idempotency_key": idempotency_key,
            "payload_digest": payload_digest,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO experiment_runs (id, experiment_version_id, status, seed, "
                "engine_name, engine_version, idempotency_key, payload_digest) VALUES "
                "(:id, :experiment_version_id, :status, :seed, :engine_name, "
                ":engine_version, :idempotency_key, :payload_digest)",
                row,
            )

        if queued_units:
            from deeptutor.experiments.models import DEFAULT_BUDGET

            if (
                self._conn.execute(
                    "SELECT COUNT(*) FROM experiment_runs WHERE status='QUEUED'"
                ).fetchone()[0]
                >= DEFAULT_BUDGET.max_pending_runs
            ):
                raise RunStateError("queue full")
            self._conn.execute(
                "UPDATE experiment_runs SET status='QUEUED',total_units=?, execution_backend='trusted_engine_worker' WHERE id=?",
                (queued_units, row["id"]),
            )
            row.update(
                status="QUEUED", total_units=queued_units, execution_backend="trusted_engine_worker"
            )
        row["reused"] = False
        return row

    def transition(
        self,
        run_id: str,
        to_status: RunStatus,
        from_states: tuple[RunStatus, ...],
        *,
        error: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        """Guarded state transition: only applies when the current status is
        one of *from_states*. Terminal states are never left (R19/§15.3).
        Returns True when the transition was applied."""
        with self._lock:
            row = self._conn.execute(
                "SELECT status FROM experiment_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if not row:
                return False
            current = RunStatus(row["status"])
            if current.is_terminal() or current not in from_states:
                return False
            assignments = ["status = ?", "error = ?", "completed_at = ?"]
            params: list[Any] = [
                to_status.value,
                error or "",
                _utcnow() if to_status.is_terminal() else None,
            ]
            for key, value in (extra or {}).items():
                assignments.append(f"{key} = ?")
                params.append(value)
            params.extend([run_id, current.value])
            changed = self._conn.execute(
                f"UPDATE experiment_runs SET {', '.join(assignments)} WHERE id = ? AND status=?",
                params,
            )
            self._conn.commit()
        return bool(changed.rowcount)

    def mark_running(self, run_id: str) -> bool:
        from deeptutor.experiments.models import DEFAULT_BUDGET

        with self._lock, self._conn:
            return bool(
                self._conn.execute(
                    """UPDATE experiment_runs SET status='RUNNING',started_at=?
               WHERE id=? AND status IN ('CREATED','QUEUED') AND execution_backend='trusted_engine_inprocess'
               AND (SELECT count(*) FROM experiment_runs WHERE status IN ('RUNNING','CANCEL_REQUESTED')) < ?""",
                    (_utcnow(), run_id, DEFAULT_BUDGET.max_concurrent_runs),
                ).rowcount
            )

    def complete_run(
        self, run_id: str, envelope: ExperimentResultEnvelope, *, token: str | None = None
    ) -> str:
        """Atomically: result insert + run SUCCEEDED (one transaction).

        Guards (R21): only an owned RUNNING run may succeed; a
        cancelled/failed run never receives a result; a second completion
        attempt is rejected instead of producing a second formal result."""
        result_json = envelope.model_dump_json()
        digest = _digest_result(envelope)
        now = _utcnow()
        from deeptutor.experiments.models import DEFAULT_BUDGET

        if len(result_json.encode()) > DEFAULT_BUDGET.max_output_bytes:
            raise RunStateError("output limit exceeded")
        with self._lock, self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT status,claim_token FROM experiment_runs WHERE id=?", (run_id,)
            ).fetchone()
            if not row or row["status"] != "RUNNING" or row["claim_token"] != token:
                raise RunStateError("run not owned or no longer running")
            try:
                self._conn.execute(
                    "INSERT INTO experiment_results (id, run_id, result_json, "
                    "result_digest, created_at) VALUES (?, ?, ?, ?, ?)",
                    (f"res_{uuid.uuid4().hex[:12]}", run_id, result_json, digest, now),
                )
                self._conn.execute(
                    "UPDATE experiment_runs SET status = ?, completed_at = ?, "
                    "error = '' WHERE id = ?",
                    (RunStatus.SUCCEEDED.value, now, run_id),
                )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        return digest

    def fail_run(self, run_id: str, error: str, status: RunStatus = RunStatus.FAILED) -> None:
        self.transition(
            run_id,
            status,
            (RunStatus.CREATED, RunStatus.RUNNING, RunStatus.QUEUED),
            error=error[:2000],
        )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM experiment_runs WHERE id = ?", (run_id,))
            row = cur.fetchone()
        return dict(row) if row else None

    def list_runs(self, version_id: str) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM experiment_runs WHERE experiment_version_id = ? "
                "ORDER BY started_at DESC",
                (version_id,),
            )
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def get_result(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            cur = self._conn.execute("SELECT * FROM experiment_results WHERE run_id = ?", (run_id,))
            row = cur.fetchone()
        return dict(row) if row else None

    def recover_stale_running(self) -> int:
        """On startup, no leftover RUNNING/CREATED run may be treated as
        succeeded. Mark them INTERRUPTED-like FAILED (server restart rule)."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE experiment_runs SET status = ?, "
                "error = 'interrupted by service restart', completed_at = ? "
                "WHERE status IN ('CREATED','RUNNING') AND worker_id IS NULL",
                (RunStatus.FAILED.value, _utcnow()),
            )
            self._conn.commit()
        return cur.rowcount

    # -- predictions (PRE_RESULT by default; no overwrite) -------------------

    def add_prediction(
        self,
        experiment_id: str,
        version_id: str,
        strategy_id: str,
        predicted_probability: float,
        confidence: float,
        reasoning: str,
        has_result: bool,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Insert a prediction. Refuses a second PRE_RESULT prediction for the
        same (version, strategy) — predictions are never overwritten (G40).
        When the run result already exists, timing is POST_RESULT; a caller
        that wants an explicit skip uses ``record_skip``."""
        timing = (
            PredictionTiming.POST_RESULT.value if has_result else PredictionTiming.PRE_RESULT.value
        )
        if not has_result:
            existing = self._conn.execute(
                "SELECT prediction_id FROM predictions WHERE version_id = ? AND strategy_id = ?",
                (version_id, strategy_id),
            ).fetchone()
            if existing:
                return None, "prediction_exists"
        row = {
            "prediction_id": f"pred_{uuid.uuid4().hex[:12]}",
            "experiment_id": experiment_id,
            "version_id": version_id,
            "strategy_id": strategy_id,
            "predicted_probability": predicted_probability,
            "confidence": confidence,
            "reasoning": reasoning,
            "created_at": _utcnow(),
            "prediction_timing": timing,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO predictions (prediction_id, experiment_id, version_id, "
                "strategy_id, predicted_probability, confidence, reasoning, created_at, "
                "prediction_timing) VALUES (:prediction_id, :experiment_id, :version_id, "
                ":strategy_id, :predicted_probability, :confidence, :reasoning, "
                ":created_at, :prediction_timing)",
                row,
            )
            self._conn.commit()
        return row, None

    def record_skip(
        self, experiment_id: str, version_id: str, strategy_id: str, has_result: bool
    ) -> dict[str, Any]:
        timing = (
            PredictionTiming.POST_RESULT.value if has_result else PredictionTiming.SKIPPED.value
        )
        row = {
            "prediction_id": f"pred_{uuid.uuid4().hex[:12]}",
            "experiment_id": experiment_id,
            "version_id": version_id,
            "strategy_id": strategy_id,
            "predicted_probability": None,
            "confidence": None,
            "reasoning": "",
            "created_at": _utcnow(),
            "prediction_timing": timing,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO predictions (prediction_id, experiment_id, version_id, "
                "strategy_id, predicted_probability, confidence, reasoning, created_at, "
                "prediction_timing) VALUES (:prediction_id, :experiment_id, :version_id, "
                ":strategy_id, :predicted_probability, :confidence, :reasoning, "
                ":created_at, :prediction_timing)",
                row,
            )
            self._conn.commit()
        return row

    def list_predictions(self, version_id: str) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM predictions WHERE version_id = ? ORDER BY created_at",
                (version_id,),
            )
            rows = cur.fetchall()
        return [dict(r) for r in rows]


_store: ExperimentStore | None = None
_store_lock = threading.Lock()


def get_experiment_store() -> ExperimentStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = ExperimentStore()
    return _store


def reset_experiment_store() -> None:
    global _store
    with _store_lock:
        if _store is not None:
            _store.close()
        _store = None

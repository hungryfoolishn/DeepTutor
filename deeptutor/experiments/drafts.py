"""Experiment Draft lifecycle (S0.2B B08, R18).

Drafts are separate from frozen versions: a session-scoped, revisioned
object holding the working spec, parameter provenance and pending
clarification questions. Only an explicit user confirm() creates a formal
Experiment+Version. Persisted in the same SQLite fact store (not Memory).
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import json
from typing import Any
import uuid

from deeptutor.experiments.models import ExperimentSpec
from deeptutor.experiments.store import ExperimentStore

_DRAFT_SCHEMA = """
CREATE TABLE IF NOT EXISTS experiment_drafts (
    draft_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    experiment_id TEXT,
    parent_version_id TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    spec_json TEXT NOT NULL,
    provenance_json TEXT NOT NULL DEFAULT '{}',
    pending_questions_json TEXT NOT NULL DEFAULT '[]',
    intent_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_drafts_by_session
    ON experiment_drafts(session_id, updated_at);
"""


class DraftStatus(str, Enum):
    NEW = "NEW"
    UNDERSTANDING = "UNDERSTANDING"
    CLARIFICATION_REQUIRED = "CLARIFICATION_REQUIRED"
    DRAFT_READY = "DRAFT_READY"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    SUPERSEDED = "SUPERSEDED"
    CANCELLED = "CANCELLED"


_TERMINAL_DRAFT = {DraftStatus.CONFIRMED, DraftStatus.SUPERSEDED, DraftStatus.CANCELLED}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


class DraftManager:
    """Revisioned draft persistence over the experiment store connection."""

    def __init__(self, store: ExperimentStore) -> None:
        self._store = store
        with store._lock:
            store._conn.executescript(_DRAFT_SCHEMA)
            store._conn.commit()

    # -- creation / updates ---------------------------------------------------

    def create_draft(
        self,
        session_id: str,
        spec: ExperimentSpec,
        provenance: dict[str, Any] | None = None,
        pending_questions: list[dict[str, Any]] | None = None,
        intent: dict[str, Any] | None = None,
        experiment_id: str | None = None,
        parent_version_id: str | None = None,
        status: DraftStatus = DraftStatus.DRAFT_READY,
    ) -> dict[str, Any]:
        now = _utcnow()
        row = {
            "draft_id": f"draft_{uuid.uuid4().hex[:12]}",
            "session_id": session_id,
            "experiment_id": experiment_id,
            "parent_version_id": parent_version_id,
            "revision": 1,
            "status": status.value,
            "spec_json": spec.model_dump_json(),
            "provenance_json": json.dumps(provenance or {}, ensure_ascii=False),
            "pending_questions_json": json.dumps(pending_questions or [], ensure_ascii=False),
            "intent_json": json.dumps(intent or {}, ensure_ascii=False),
            "created_at": now,
            "updated_at": now,
        }
        with self._store._lock, self._store._conn:
            self._store._conn.execute("BEGIN IMMEDIATE")
            if self.latest_session_draft(session_id):
                raise StaleDraftRevision("session already has an active draft")
            self._store._conn.execute(
                "INSERT INTO experiment_drafts (draft_id, session_id, experiment_id, "
                "parent_version_id, revision, status, spec_json, provenance_json, "
                "pending_questions_json, intent_json, created_at, updated_at) VALUES "
                "(:draft_id, :session_id, :experiment_id, :parent_version_id, :revision, "
                ":status, :spec_json, :provenance_json, :pending_questions_json, "
                ":intent_json, :created_at, :updated_at)",
                row,
            )
            self._store._conn.commit()
        return self.get_draft(row["draft_id"])  # type: ignore[return-value]

    def update_draft(
        self,
        draft_id: str,
        *,
        spec: ExperimentSpec | None = None,
        provenance: dict[str, Any] | None = None,
        pending_questions: list[dict[str, Any]] | None = None,
        intent: dict[str, Any] | None = None,
        status: DraftStatus | None = None,
        expect_revision: int | None = None,
    ) -> dict[str, Any] | None:
        """Bump the revision. Late writes carrying an old revision are
        rejected (stale-response protection, §10.4)."""
        current = self.get_draft(draft_id)
        if not current:
            return None
        if expect_revision is not None and int(current["revision"]) != expect_revision:
            raise StaleDraftRevision(
                f"draft {draft_id} is at revision {current['revision']}, "
                f"write carried {expect_revision}"
            )
        if DraftStatus(current["status"]) in _TERMINAL_DRAFT:
            raise DraftTerminalError(f"draft {draft_id} is {current['status']}")
        now = _utcnow()
        with self._store._lock:
            assignments = ["revision = revision + 1", "updated_at = ?"]
            params: list[Any] = [now]
            if spec is not None:
                assignments.append("spec_json = ?")
                params.append(spec.model_dump_json())
            if provenance is not None:
                assignments.append("provenance_json = ?")
                params.append(json.dumps(provenance, ensure_ascii=False))
            if pending_questions is not None:
                assignments.append("pending_questions_json = ?")
                params.append(json.dumps(pending_questions, ensure_ascii=False))
            if intent is not None:
                assignments.append("intent_json = ?")
                params.append(json.dumps(intent, ensure_ascii=False))
            if status is not None:
                assignments.append("status = ?")
                params.append(status.value)
            params.extend([draft_id, current["revision"]])
            changed = self._store._conn.execute(
                f"UPDATE experiment_drafts SET {', '.join(assignments)} WHERE draft_id = ? AND revision = ?",
                params,
            )
            self._store._conn.commit()
            if not changed.rowcount:
                raise StaleDraftRevision(draft_id)
            return self.get_draft(draft_id)

    def confirm(self, draft_id: str, session_id: str, revision: int) -> dict[str, Any]:
        store = self._store
        with store._lock, store._conn:
            store._conn.execute("BEGIN IMMEDIATE")
            draft = self.get_draft(draft_id)
            if not draft or draft["session_id"] != session_id:
                raise KeyError(draft_id)
            if (
                draft["revision"] != revision
                or draft["status"] != DraftStatus.DRAFT_READY.value
                or draft["pending_questions"]
            ):
                raise StaleDraftRevision("草稿已变化或尚有待澄清的问题")
            spec = draft["spec"]
            experiment = store.create_experiment(spec.title, spec.experiment_type, commit=False)
            version = store.create_version(
                experiment["id"], spec, parent_version_id=draft["parent_version_id"], commit=False
            )
            store._conn.execute(
                "UPDATE experiment_drafts SET status='CONFIRMED', revision=revision+1, experiment_id=?,updated_at=? WHERE draft_id=?",
                (experiment["id"], _utcnow(), draft_id),
            )
            return {"draft_id": draft_id, "experiment": experiment, "version": version}

    # -- reads ----------------------------------------------------------------

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._store._lock:
            cur = self._store._conn.execute(
                "SELECT * FROM experiment_drafts WHERE draft_id = ?", (draft_id,)
            )
            row = cur.fetchone()
        if not row:
            return None
        out = dict(row)
        out["spec"] = ExperimentSpec.model_validate_json(out.pop("spec_json"))
        out["provenance"] = json.loads(out.pop("provenance_json"))
        out["pending_questions"] = json.loads(out.pop("pending_questions_json"))
        out["intent"] = json.loads(out.pop("intent_json"))
        return out

    def list_drafts(self, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._store._lock:
            if session_id is not None:
                cur = self._store._conn.execute(
                    "SELECT draft_id FROM experiment_drafts WHERE session_id = ? "
                    "ORDER BY updated_at DESC",
                    (session_id,),
                )
            else:
                cur = self._store._conn.execute(
                    "SELECT draft_id FROM experiment_drafts ORDER BY updated_at DESC"
                )
            rows = cur.fetchall()
        return [self.get_draft(r["draft_id"]) for r in rows]  # type: ignore[misc]

    def latest_session_draft(self, session_id: str) -> dict[str, Any] | None:
        drafts = self.list_drafts(session_id)
        open_drafts = [d for d in drafts if DraftStatus(d["status"]) not in _TERMINAL_DRAFT]
        return open_drafts[0] if open_drafts else None


class StaleDraftRevision(Exception):
    """A write carried an outdated revision."""


class DraftTerminalError(Exception):
    """A terminal draft cannot be modified."""

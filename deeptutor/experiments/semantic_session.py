"""Append-only candidate snapshots and guarded promotion into the existing version store."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
import uuid

from .drafts import StaleDraftRevision
from .semantic import (
    PROMPT,
    SWITCH,
    Edit,
    Proposal,
    as_spec,
    deterministic,
    observations,
    prompt,
    reduce_turn,
    requested,
)


def enabled():
    return os.getenv("EXPERIMENT_SEMANTIC_STATE_V2") == "1"


def key():
    return uuid.uuid4().hex


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def view(s):
    if not s or s["status"] == "CANCELLED":
        return None
    spec = {
        "question": s["question"],
        "hypothesis": s["hypothesis"],
        "assumptions": s["assumptions"] + s.get("proposed_assumptions", []),
        "parameters": s["values"],
        "strategies": [],
    }
    if not s["pending_questions"]:
        spec = as_spec(s).model_dump(mode="json")
    return {**s, "spec": spec, "provenance": {k: v["source"] for k, v in s["sources"].items()}}


def projection(s, old):
    if s["pending_questions"]:
        return "CLARIFY"
    if "FORK" in s["requested_actions"]:
        return "FORK_VERSION"
    return "UPDATE_DRAFT" if old and old["draft_id"] == s["draft_id"] else "CREATE_EXPERIMENT"


class SemanticSession:
    def __init__(self, store, client=None):
        self.store = store
        self.client = client
        self.db = store._conn
        with store._lock:
            self.db.execute("""CREATE TABLE IF NOT EXISTS experiment_semantic_events(
              session TEXT NOT NULL, revision INTEGER NOT NULL, request TEXT NOT NULL,
              digest TEXT NOT NULL, state TEXT NOT NULL, response TEXT NOT NULL,
              PRIMARY KEY(session,revision), UNIQUE(session,request))""")

    def read(self, session, revision=None):
        with self.store._lock:
            row = self.db.execute(
                "SELECT state FROM experiment_semantic_events WHERE session=? AND (? IS NULL OR revision=?) ORDER BY revision DESC LIMIT 1",
                (session, revision, revision),
            ).fetchone()
        return json.loads(row[0]) if row else {}

    def duplicate(self, session, request, digest):
        with self.store._lock:
            row = self.db.execute(
                "SELECT digest,response FROM experiment_semantic_events WHERE session=? AND request=?",
                (session, request),
            ).fetchone()
        if row:
            if row[0] != digest:
                raise StaleDraftRevision("REQUEST_CONFLICT")
            return json.loads(row[1])

    def save(self, session, request, digest, s, response):
        self.db.execute(
            "INSERT INTO experiment_semantic_events VALUES(?,?,?,?,?,?)",
            (session, s["revision"], request, digest, encode(s), encode(response)),
        )

    def restore(self, session, old, text):
        if not old:
            raise ValueError("REFERENCE_REQUIRED")
        if re.search("撤销|撤回", text):
            prior = self.read(session, old["revision"] - 1)
            if prior and prior["draft_id"] == old["draft_id"]:
                return prior
            raise ValueError("REFERENCE_REQUIRED")
        number = re.search(r"[Vv](\d+)", text)
        count = re.search(r"(\d+)次", text)
        if not (number or count):
            raise ValueError("REFERENCE_REQUIRED")
        with self.store._lock:
            rows = self.db.execute(
                "SELECT state FROM experiment_semantic_events WHERE session=?", (session,)
            ).fetchall()
        matches = {}
        for row in rows:
            s = json.loads(row[0])
            if s["status"] != "CONFIRMED":
                continue
            if number and s.get("version_number") != int(number[1]):
                continue
            if count and s["values"].get("attempts") != int(count[1]):
                continue
            matches[s["version_id"]] = s
        if len(matches) != 1:
            raise ValueError("REFERENCE_REQUIRED")
        return next(iter(matches.values()))

    async def message(self, session, text, request, expected, use_llm=False):
        if not session or not request or expected is None:
            raise ValueError("MISSING_BINDING")
        digest = sha256(encode([text, expected, use_llm]).encode()).hexdigest()
        cached = self.duplicate(session, request, digest)
        if cached:
            return cached
        old = self.read(session)
        if old.get("revision", 0) != expected:
            raise StaleDraftRevision("STALE_PROPOSAL")
        base = {} if old.get("status") == "CANCELLED" else old
        if use_llm:
            from deeptutor.services.llm.client import get_llm_client

            raw = await (self.client or get_llm_client()).complete(
                prompt(text, base), system_prompt=PROMPT
            )
            proposal = Proposal.model_validate_json(raw)
        else:
            proposal = deterministic(text, base)
        evidence, amb = observations(text, base)
        actions = requested(text)
        if re.search("恢复|引用|使用上|撤销|撤回|复制", text):
            base = self.restore(session, base, text)
            # Reference resolution is server owned. A reference alone copies
            # values without injecting the count in its selector as a new edit.
            if not proposal.edits and not re.search("取消|关闭|去掉", text):
                proposal = proposal.model_copy(update={"hypothesis": base["hypothesis"]})
        elif re.search("刚才|上一个版本", text):
            raise ValueError("REFERENCE_REQUIRED")
        if proposal.goal in ("chat", "request") and not proposal.edits and not base and evidence:
            # Under-proposed setup: the adapter verified these parameters from
            # the user's own text, so establishment proceeds from evidence even
            # though the model classified the turn as chat or a bare request.
            proposal = proposal.model_copy(
                update={
                    "goal": "new",
                    "edits": [Edit(op="SET", parameter=k, value=v) for k, v in evidence.items()],
                }
            )
        if (
            proposal.goal == "request"
            and not proposal.edits
            and not actions
            and "ambiguous_increment" not in base
        ):
            # A pending increment-ambiguity answer ("第一个") is resolved inside
            # the reducer even when the model files the turn as a bare request;
            # only genuinely empty requests short-circuit here.
            raise ValueError("NO_CHANGE")
        fresh = not base or base.get("status") == "CONFIRMED" or re.search(SWITCH, text)
        did = key() if fresh else old["draft_id"]
        transition = key()
        try:
            s = reduce_turn(base, proposal, text, request, did, expected + 1)
        except ValueError as exc:
            if str(exc) == "NO_CHANGE" and actions:
                return dict(
                    action="REQUEST",
                    message="已记录请求，未执行。请在工作区选择操作。",
                    requested_actions=actions,
                    draft=view(old),
                )
            raise
        if base and not re.search(SWITCH, text):
            s["parent_version_id"] = base.get("version_id") or base.get("parent_version_id")
            if "FORK" in actions:
                s.pop("experiment_id", None)
        s.pop("version_id", None)
        s.pop("version_number", None)
        s.update(
            transition_id=transition,
            proposal_id=key(),
            request_id=request,
            proposal=proposal.model_dump(),
        )
        if s.get("proposed_assumptions"):
            s["assumption_source"] = "MODEL_PROPOSED"
        result = dict(
            action=projection(s, old),
            draft=view(s),
            message="候选条件须确认，尚未执行。"
            if not s["pending_questions"]
            else "请先补充实验条件。",
        )
        with self.store._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            cached = self.duplicate(session, request, digest)
            if cached:
                return cached
            if self.read(session).get("revision", 0) != expected:
                raise StaleDraftRevision("STALE_PROPOSAL")
            self.save(session, request, digest, s, result)
        return result

    def close(self, session, draft_id, expected, confirm):
        with self.store._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old = self.read(session)
            if not old or old["draft_id"] != draft_id:
                raise KeyError(draft_id)
            if old["revision"] != expected or old["status"] in ("CONFIRMED", "CANCELLED"):
                raise StaleDraftRevision("STALE_PROPOSAL")
            old["revision"] += 1
            result = {"draft_id": draft_id, "revision": old["revision"]}
            if confirm:
                if old["pending_questions"] or old["status"] != "DRAFT_READY":
                    raise StaleDraftRevision("PENDING")
                spec = as_spec(old)
                from .service import ExperimentService

                ExperimentService(self.store).check_admission(spec)
                experiment = (
                    self.store.get_experiment(old["experiment_id"])
                    if old.get("experiment_id")
                    else self.store.create_experiment(
                        spec.title, spec.experiment_type, commit=False
                    )
                )
                version = self.store.create_version(
                    experiment["id"], spec, old.get("parent_version_id"), commit=False
                )
                version = self.store.get_version(version["id"])
                old.update(
                    status="CONFIRMED",
                    confirmed=True,
                    feasibility="READY",
                    version_id=version["id"],
                    version_number=version["version_number"],
                    experiment_id=experiment["id"],
                )
                for source in old["sources"].values():
                    source.update(
                        confirmed=True, confirmed_at=datetime.now(timezone.utc).isoformat()
                    )
                result.update(experiment=experiment, version=version)
            else:
                old.update(status="CANCELLED")
            result["status"] = old["status"]
            self.save(session, key(), "terminal", old, result)
            return result

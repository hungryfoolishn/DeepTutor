"""Architecture-B live runner: every user turn goes through the semantic proposal path.

Differences from the architecture-A harness are deliberate and disclosed:
- every turn sends one model request (proposal first, server validation after),
  so no shadow calls and no deterministic pre-routing;
- repetitions 2 and 3 of risk scenarios are fully independent multi-turn runs
  (architecture A replays cached prefix state instead);
- refusals are server-side ValueErrors mapped through the frozen REFUSALS table.
"""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import uuid

import httpx
from pydantic import ValidationError

from deeptutor.experiments.semantic import PROMPT
from deeptutor.experiments.semantic_session import SemanticSession, view
from deeptutor.experiments.store import ExperimentStore
from deeptutor.services.llm.config import get_llm_config
from scripts.cognitive_lab.live import DATASETS, ENDPOINT, LIMITS, MODEL, RISK, SerialClient

# Frozen refusal-code → routing-action mapping (R1.6 freeze). Unknown codes
# surface verbatim so nothing is silently absorbed.
REFUSALS = {
    "UNSUPPORTED_MODEL": "UNSUPPORTED",
    "UNAUTHORIZED": "UNAUTHORIZED",
    "NON_EXPERIMENT": "NON_EXPERIMENT",
    "NO_CHANGE": "NON_EXPERIMENT",
    "INVALID_INPUT": "INVALID_INPUT",
    "INVALID_PARAMETER": "INVALID_INPUT",
    "RESOURCE_REJECTED": "INVALID_INPUT",
    "UNSUPPORTED_REMOVAL": "INVALID_INPUT",
    "CONFLICT": "INVALID_INPUT",
    "REFERENCE_REQUIRED": "REFERENCE_REQUIRED",
    "STALE_CLARIFICATION": "REFERENCE_REQUIRED",
    "REQUEST_CONFLICT": "REQUEST_CONFLICT",
}

# Marker turn inside a scenario: confirm the current draft into an immutable
# version, as a user pressing the confirm button would.
CONFIRM = "CONFIRM"


async def turn(sess, session, text, expected):
    """One user turn against the semantic session. Never mutates on refusal."""
    request = uuid.uuid4().hex
    out = dict(action=None, refusal=None, draft=None)
    try:
        result = await sess.message(session, text, request, expected, use_llm=True)
        out["action"] = result["action"]
        out["draft"] = result["draft"]
    except ValidationError:
        out["action"] = "SCHEMA_ERROR"
        out["refusal"] = "PROPOSAL_PARSE"
        out["draft"] = view(sess.read(session))
        if sess.client.call:
            out["schema_raw"] = sess.client.call.get("raw")
    except ValueError as exc:
        code = str(exc)
        out["action"] = REFUSALS.get(code, code)
        out["refusal"] = code
        out["draft"] = view(sess.read(session))
    return out, request


def sample(client, session, expected, text, final, out, request):
    row = dict(
        case=client.case,
        final=final,
        shadow=False,
        session=session,
        request=request,
        revision_before=expected,
        text=text,
        action=out["action"],
        refusal=out["refusal"],
    )
    call = client.call or {}
    for key in (
        "request",
        "prompt_sha256",
        "input_tokens",
        "output_tokens",
        "http",
        "model",
        "finish",
        "seconds",
        "raw",
    ):
        if key in call:
            row[key] = call[key]
    if "schema_raw" in out:
        row["schema_raw"] = out["schema_raw"]
    draft = out["draft"]
    if draft:
        row.update(
            draft_id=draft["draft_id"],
            revision=draft["revision"],
            status=draft["status"],
            questions=[q["topic"] for q in draft["pending_questions"]],
            values=draft.get("values"),
            model=draft.get("model"),
            changes=draft.get("changes"),
            requested_actions=draft.get("requested_actions"),
            provenance=draft["provenance"],
            sources=draft.get("sources"),
            spec=draft["spec"],
        )
    return row


async def run_b(folder, dataset="legacy", limits=LIMITS, only=()):
    rows_source, frozen_hash = DATASETS[dataset]
    if hashlib.sha256(rows_source.read_bytes()).hexdigest() != frozen_hash:
        raise ValueError("dataset changed")
    config = get_llm_config()
    if config.model != MODEL or config.base_url.rstrip("/") != ENDPOINT or not config.api_key:
        raise ValueError("configuration mismatch")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = ExperimentStore(folder / "drafts.sqlite")
    cases = [row for row in json.loads(rows_source.read_bytes()) if not only or row["id"] in only]
    with (folder / "live.jsonl").open("x") as ledger:
        async with httpx.AsyncClient(
            timeout=60,
            transport=httpx.AsyncHTTPTransport(retries=0),
            follow_redirects=False,
            trust_env=False,
        ) as http:
            client = SerialClient(http, config.api_key, ledger, limits=limits)
            client.log(
                dict(
                    dataset=frozen_hash,
                    dataset_name=dataset,
                    only=sorted(only),
                    architecture="b",
                    protocol="anthropic",
                    prompt=hashlib.sha256(PROMPT.encode()).hexdigest(),
                    model=MODEL,
                    limits=list(limits),
                    commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                )
            )
            sess = SemanticSession(store, client=client)
            try:
                for rep in (1, 2, 3):
                    for row in cases:
                        if rep > 1 and row["id"] not in RISK:
                            continue
                        session = f"{rep}-{row['id']}"
                        turns = row["turns"]
                        for i, text in enumerate(turns):
                            final = i == len(turns) - 1
                            expected = sess.read(session).get("revision", 0)
                            if text == CONFIRM:
                                state = sess.read(session)
                                try:
                                    closed = sess.close(
                                        session, state["draft_id"], state["revision"], True
                                    )
                                except Exception as exc:  # recorded verbatim, never absorbed
                                    closed = None
                                    client.log(
                                        dict(
                                            case=[row["id"], rep, i],
                                            confirm_error=f"{type(exc).__name__}: {exc}",
                                        )
                                    )
                                if closed:
                                    client.log(
                                        dict(
                                            case=[row["id"], rep, i],
                                            confirm=dict(
                                                version_number=closed.get("version_number"),
                                                status=closed.get("status"),
                                                version_id=closed.get("version", {}).get("id"),
                                            ),
                                        )
                                    )
                                continue
                            client.case = [row["id"], rep, i + 1]
                            client.call = None
                            client.error = None
                            out, request = await turn(sess, session, text, expected)
                            if client.error:
                                raise RuntimeError(client.error)
                            client.log(sample(client, session, expected, text, final, out, request))
                            print(
                                client.count,
                                client.inputs,
                                client.outputs,
                                client.case,
                                out["action"],
                                flush=True,
                            )
            finally:
                client.log(
                    dict(
                        requests=client.count,
                        input_tokens=client.inputs,
                        output_tokens=client.outputs,
                        experiments=len(store.list_experiments()),
                    )
                )
    store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--authorized-output", type=Path, required=True)
    parser.add_argument("--dataset", choices=("legacy", "challenge"), default="legacy")
    parser.add_argument("--limit", type=int, nargs=3, metavar=("REQUESTS", "IN", "OUT"))
    parser.add_argument("--only", type=int, nargs="*", default=())
    args = parser.parse_args()
    os.umask(0o077)
    asyncio.run(
        run_b(
            args.authorized_output,
            args.dataset,
            limits=tuple(args.limit) if args.limit else LIMITS,
            only=set(args.only),
        )
    )

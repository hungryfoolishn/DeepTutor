"""Explicit, single-use, serial evaluation against DeepTutor's configured Ark endpoint."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import httpx

from deeptutor.experiments.drafts import DraftManager, DraftStatus
from deeptutor.experiments.nl_pipeline import _SYSTEM_PROMPT, UnderstandingPipeline
from deeptutor.experiments.store import ExperimentStore
from deeptutor.services.llm.config import get_llm_config

DATA = Path("tests/experiments/evaluation/scenarios.json")
HASH = "15246a1a9f140c5c4487552a033968605ade72dd5e58f99c2111b708a3f6f2be"
MODEL = "deepseek-v4.1-flash-economy"
ENDPOINT = "https://ark.cn-beijing.volces.com/api/coding"
RISK = (7, 9, 10, 15, 21, 27, 28, 36, 43, 52, 60, 69)
# R1 authorization (2026-12-28): 600 requests, 1M input tokens, 360k output tokens
# across preflight, both formal architectures and stability repeats. Concurrency 1,
# zero retries, single provider batch per ledger. No per-request cost metering
# available from this endpoint, so monetary cost stays UNKNOWN and is never zeroed.
LIMITS = (600, 1000000, 360000)
CHALLENGE = Path("tests/experiments/evaluation/challenge.json")
CHALLENGE_HASH = "4d9f2b463daee9f3661693f4c0bb75716eb388ca4d313133ff93abe9d52a1fba"
DATASETS = {"legacy": (DATA, HASH), "challenge": (CHALLENGE, CHALLENGE_HASH)}


class SerialClient:
    def __init__(self, http, key, ledger, limits=LIMITS):
        self.http = http
        self.key = key
        self.ledger = ledger
        self.limits = limits
        self.count = self.inputs = self.outputs = 0
        self.error = None
        self.call = None
        self.previous = {}

    def log(self, data):
        self.ledger.write(json.dumps(data, ensure_ascii=False) + "\n")
        self.ledger.flush()

    async def complete(self, prompt, system_prompt):
        previous = self.previous.get(tuple(getattr(self, "case", ())))
        if previous:
            if previous["prompt_sha256"] != hashlib.sha256(prompt.encode()).hexdigest():
                self.error = "prefix_changed"
                raise ValueError(self.error)
            self.call = previous
            return previous["raw"]
        reserve = len((prompt + system_prompt).encode()) + 256
        if (
            self.error
            or self.call
            or self.count >= self.limits[0]
            or self.inputs + reserve > self.limits[1]
            or self.outputs + 512 > self.limits[2]
        ):
            self.error = "budget_or_duplicate"
            raise ValueError(self.error)
        self.count += 1
        self.call = {
            "request": self.count,
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        }
        self.log({"sent": self.count, "reserve": reserve, "case": self.case})
        start = time.monotonic()
        try:
            res = await self.http.post(
                ENDPOINT + "/v1/messages",
                headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                json={
                    "model": MODEL,
                    "system": system_prompt,
                    "messages": [
                        {"role": "user", "content": prompt},
                    ],
                    "thinking": {"type": "disabled"},
                    "max_tokens": 512,
                    "temperature": 0,
                    "stream": False,
                },
            )
            self.call["http"] = res.status_code
            res.raise_for_status()
            data = res.json()
            usage = data["usage"]
            inp = sum(
                usage.get(k, 0) or 0
                for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
            )
            out = usage["output_tokens"]
            self.inputs += inp
            self.outputs += out
            if not (0 < inp <= reserve and 0 <= out <= 512):
                raise ValueError("metering")
            raw = "".join(block["text"] for block in data["content"] if block["type"] == "text")
            if self.key in raw:
                raise ValueError("redaction")
            self.call.update(
                input_tokens=inp,
                output_tokens=out,
                model=data["model"],
                finish=data["stop_reason"],
                raw=raw,
                seconds=round(time.monotonic() - start, 3),
            )
            return raw
        except Exception as exc:
            self.error = type(exc).__name__
            self.log({"error": self.error, **self.call})
            raise


async def run(folder, prior_log=None, limits=LIMITS, dataset="legacy", only=()):
    rows_source, frozen_hash = DATASETS[dataset]
    if hashlib.sha256(rows_source.read_bytes()).hexdigest() != frozen_hash:
        raise ValueError("dataset changed")
    config = get_llm_config()
    if config.model != MODEL or config.base_url.rstrip("/") != ENDPOINT or not config.api_key:
        raise ValueError("configuration mismatch")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    store = ExperimentStore(folder / "drafts.sqlite")
    manager = DraftManager(store)
    with (folder / "live.jsonl").open("x") as ledger:
        async with httpx.AsyncClient(
            timeout=60,
            transport=httpx.AsyncHTTPTransport(retries=0),
            follow_redirects=False,
            trust_env=False,
        ) as http:
            client = SerialClient(http, config.api_key, ledger, limits=limits)
            if prior_log:
                records = [json.loads(line) for line in prior_log.read_text().splitlines()]
                if records[0]["dataset"] != frozen_hash:
                    raise ValueError("dataset mismatch")
                for entry in records:
                    if "sent" in entry:
                        client.count += 1
                        client.inputs += entry["reserve"]
                        client.outputs += 512
                        reserve = entry["reserve"]
                    if "raw" in entry:
                        client.inputs += entry["input_tokens"] - reserve
                        client.outputs += entry["output_tokens"] - 512
                        client.previous[tuple(entry["case"])] = entry
            client.log(
                dict(
                    dataset=frozen_hash,
                    dataset_name=dataset,
                    only=list(only),
                    architecture="a",
                    protocol="anthropic",
                    prior_reservation=[client.count, client.inputs, client.outputs],
                    prompt=hashlib.sha256(_SYSTEM_PROMPT.encode()).hexdigest(),
                    model=MODEL,
                    limits=list(limits),
                    commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                )
            )
            pipeline = UnderstandingPipeline(manager, client=client)
            cache = {}
            cases = [
                row for row in json.loads(rows_source.read_bytes()) if not only or row["id"] in only
            ]
            for rep in range(1, 4):
                for row in cases:
                    if rep > 1 and row["id"] not in RISK:
                        continue
                    session = f"{rep}-{row['id']}"
                    turns = row["turns"]
                    prior = None
                    for i, text in enumerate(turns):
                        if text == "CONFIRM":
                            # Confirm the live draft into an immutable version,
                            # mirroring the user pressing the confirm button.
                            if prior and manager.latest_session_draft(session) is None:
                                manager.create_draft(
                                    session,
                                    prior["spec"],
                                    provenance=prior["provenance"],
                                    pending_questions=prior["pending_questions"],
                                    intent=prior["intent"],
                                    status=DraftStatus(prior["status"]),
                                )
                            current = manager.latest_session_draft(session)
                            if current:
                                try:
                                    closed = manager.confirm(
                                        current["draft_id"], session, current["revision"]
                                    )
                                except Exception as exc:  # recorded verbatim, never absorbed
                                    client.log(
                                        dict(
                                            case=[row["id"], rep, i],
                                            confirm_error=f"{type(exc).__name__}: {exc}",
                                        )
                                    )
                                else:
                                    client.log(
                                        dict(
                                            case=[row["id"], rep, i],
                                            confirm=dict(
                                                version_number=closed["version"]["version_number"],
                                                status="CONFIRMED",
                                                version_id=closed["version"]["id"],
                                            ),
                                        )
                                    )
                            else:
                                client.log(dict(case=[row["id"], rep, i], confirm_error="no_draft"))
                            continue
                        prefix = tuple(turns[: i + 1])
                        final = i == len(turns) - 1
                        if not final and prefix in cache:
                            prior = cache[prefix]
                            continue
                        if prior and manager.latest_session_draft(session) is None:
                            manager.create_draft(
                                session,
                                prior["spec"],
                                provenance=prior["provenance"],
                                pending_questions=prior["pending_questions"],
                                intent=prior["intent"],
                                status=DraftStatus(prior["status"]),
                            )
                        client.case = [row["id"], rep, i + 1]
                        client.call = None
                        result = await pipeline.handle_message(session, text)
                        if client.error:
                            raise RuntimeError(client.error)
                        shadow = client.call is None
                        if shadow:
                            # Observe the model separately without changing the server's guard decision.
                            await pipeline._llm_intent(text, prior)
                        draft = result["draft"]
                        if not final:
                            cache[prefix] = draft
                        if tuple(client.case) in client.previous:
                            prior = draft
                            continue
                        sample = dict(
                            case=client.case,
                            final=final,
                            shadow=shadow,
                            action=result["action"],
                            text=text,
                            **client.call,
                        )
                        if draft:
                            sample.update(
                                status=draft["status"],
                                questions=[q["topic"] for q in draft["pending_questions"]],
                                spec=draft["spec"].model_dump(mode="json"),
                                provenance=draft["provenance"],
                            )
                        client.log(sample)
                        prior = draft
                        print(client.count, client.inputs, client.outputs, client.case, flush=True)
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
    parser.add_argument("--prior-log", type=Path)
    parser.add_argument("--limit", type=int, nargs=3, metavar=("REQUESTS", "IN", "OUT"))
    parser.add_argument("--dataset", choices=("legacy", "challenge"), default="legacy")
    parser.add_argument("--only", type=int, nargs="*", default=())
    args = parser.parse_args()
    os.umask(0o077)
    asyncio.run(
        run(
            args.authorized_output,
            args.prior_log,
            limits=tuple(args.limit) if args.limit else LIMITS,
            dataset=args.dataset,
            only=set(args.only),
        )
    )

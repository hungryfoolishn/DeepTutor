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
ENDPOINT = "https://ark.cn-beijing.volces.com/api/plan/v3"
RISK = (7, 9, 10, 15, 21, 27, 28, 36, 43, 52, 60, 69)
LIMITS = (120, 240000, 60000)


class SerialClient:
    def __init__(self, http, key, ledger):
        self.http = http
        self.key = key
        self.ledger = ledger
        self.count = self.inputs = self.outputs = 0
        self.error = None
        self.call = None

    def log(self, data):
        self.ledger.write(json.dumps(data, ensure_ascii=False) + "\n")
        self.ledger.flush()

    async def complete(self, prompt, system_prompt):
        reserve = len((prompt + system_prompt).encode()) + 256
        if (
            self.error
            or self.call
            or self.count >= LIMITS[0]
            or self.inputs + reserve > LIMITS[1]
            or self.outputs + 512 > LIMITS[2]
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
                ENDPOINT + "/chat/completions",
                headers={"Authorization": "Bearer " + self.key},
                json={
                    "model": MODEL,
                    "messages": [
                        {"role": "system", "content": system_prompt},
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
            inp, out = usage["prompt_tokens"], usage["completion_tokens"]
            self.inputs += inp
            self.outputs += out
            if not (0 < inp <= reserve and 0 <= out <= 512):
                raise ValueError("metering")
            choice = data["choices"][0]
            raw = choice["message"]["content"] or ""
            if self.key in raw:
                raise ValueError("redaction")
            self.call.update(
                input_tokens=inp,
                output_tokens=out,
                model=data["model"],
                finish=choice["finish_reason"],
                raw=raw,
                seconds=round(time.monotonic() - start, 3),
            )
            return raw
        except Exception as exc:
            self.error = type(exc).__name__
            self.log({"error": self.error, **self.call})
            raise


async def run(folder):
    if hashlib.sha256(DATA.read_bytes()).hexdigest() != HASH:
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
            client = SerialClient(http, config.api_key, ledger)
            client.log(
                dict(
                    dataset=HASH,
                    prompt=hashlib.sha256(_SYSTEM_PROMPT.encode()).hexdigest(),
                    model=MODEL,
                    limits=LIMITS,
                    commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                )
            )
            pipeline = UnderstandingPipeline(manager, client=client)
            cache = {}
            for rep in range(1, 4):
                for row in json.loads(DATA.read_bytes()):
                    if rep > 1 and row["id"] not in RISK:
                        continue
                    session = f"{rep}-{row['id']}"
                    turns = row["turns"]
                    prior = None
                    for i, text in enumerate(turns):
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
    os.umask(0o077)
    asyncio.run(run(parser.parse_args().authorized_output))

"""Offline harness check: drives the architecture-B runner with a deterministic
proposal stub (EVAL-1 style replay). No provider calls; validates the frozen
challenge expectations are reachable by the best-case proposal path and that
ledger mechanics (sessions, confirm turns, footers) work end to end."""

import argparse
import asyncio
import json
from pathlib import Path
import tempfile

from deeptutor.experiments.semantic import PROMPT, deterministic
from scripts.cognitive_lab.live import CHALLENGE
import scripts.cognitive_lab.r1.semantic_run as sr


class StubSerial:
    """Same surface as live.SerialClient but answers from the deterministic adapter."""

    def __init__(self, http, key, ledger, limits=sr.LIMITS):
        self.ledger = ledger
        self.limits = limits
        self.count = self.inputs = self.outputs = 0
        self.error = None
        self.call = None
        self.case = None

    def log(self, data):
        self.ledger.write(json.dumps(data, ensure_ascii=False) + "\n")

    async def complete(self, prompt, system_prompt):
        assert system_prompt == PROMPT
        payload = json.loads(prompt)
        context = payload["context"] or {}
        state = {"values": context.get("values") or {}, "model": context.get("model")}
        proposal = deterministic(payload["user"], state)
        reserve = len((prompt + system_prompt).encode()) + 256
        self.log({"sent": self.count + 1, "reserve": reserve, "case": self.case})
        self.call = dict(
            raw=proposal.model_dump_json(),
            input_tokens=len(prompt.encode()),
            output_tokens=len(proposal.model_dump_json().encode()),
            http=200,
            model="deterministic-stub",
            finish="stop",
        )
        self.count += 1
        self.inputs += self.call["input_tokens"]
        self.outputs += self.call["output_tokens"]
        return self.call["raw"]


def main(out):
    sr.get_llm_config = lambda: type(
        "C", (), {"model": sr.MODEL, "base_url": sr.ENDPOINT, "api_key": "stub"}
    )()
    sr.SerialClient = StubSerial
    if out is not None:
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        asyncio.run(sr.run_b(out, dataset="challenge"))
        rows = [json.loads(s) for s in (out / "live.jsonl").read_text().splitlines()]
    else:
        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(sr.run_b(Path(tmp), dataset="challenge"))
            rows = [json.loads(s) for s in (Path(tmp) / "live.jsonl").read_text().splitlines()]
    header, footer, samples = rows[0], rows[-1], rows[1:-1]
    assert header["dataset_name"] == "challenge" and header["architecture"] == "b"
    finals = [r for r in samples if r.get("final")]
    confirms = [r for r in samples if "confirm" in r]
    errors = [r for r in samples if "confirm_error" in r]
    print(
        f"requests={footer['requests']} finals={len(finals)} confirms={len(confirms)} confirm_errors={len(errors)} experiments={footer['experiments']}"
    )
    cases = {c["id"]: c for c in json.loads(CHALLENGE.read_bytes())}
    # Cases the deterministic stub cannot reach (documented, not failures):
    # 112 needs the model to propose 2000 from 两千 (stub has no numeral parser);
    # 136 needs the model to propose the REVIEW action for an unstated keyword.
    WAIVERS = {112, 136}
    # Deterministic best case should reproduce every route expectation exactly.
    by_id = {r["case"][0]: r for r in finals if r["case"][1] == 1}
    bad = []
    for cid, case in cases.items():
        row = by_id[cid]
        route = (
            "refuse"
            if row["refusal"] or row["action"] in ("REQUEST",)
            else ("ask" if row.get("questions") else "ready")
        )
        if route != case["expected"] and cid not in WAIVERS:
            bad.append((cid, case["expected"], route, row["action"], row["refusal"]))
    for entry in bad:
        print("ROUTE-MISMATCH", entry)
    return bad


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    bad = main(args.out)
    raise SystemExit(1 if bad else 0)

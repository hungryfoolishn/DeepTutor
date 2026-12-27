"""Reconstruct request paths from saved first-round prefixes, without model calls."""

from collections import Counter
import hashlib
import json
from pathlib import Path

from deeptutor.experiments.nl_pipeline import _SYSTEM_PROMPT
from scripts.cognitive_lab.score_live import DATA, score

root = Path("docs/cognitive-experiment-lab")
old = root / "s0.2abc/evidence/real-llm"
out = root / "s0.2b-r1/evidence"


def dump(name, value):
    (out / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def main():
    live = score(old)
    replay = score(old, True)
    for name, record in [("scores", live), ("replay", replay)]:
        assert json.loads(json.dumps(record)) == json.loads((old / (name + ".json")).read_text())
    cases = json.loads(DATA.read_text())
    truth = json.loads(
        DATA.with_name("live-rubric.md").read_text().split("```json")[1].split("```")[0]
    )
    requests = {}
    repeated = {}
    for file in ("original", "coding"):
        lines = list(map(json.loads, (old / (file + ".jsonl")).read_text().splitlines()))
        assert lines[0]["prompt"] == hashlib.sha256(_SYSTEM_PROMPT.encode()).hexdigest()
        for r in lines:
            if "raw" not in r:
                continue
            i, rep, n = r["case"]
            if rep > 1:
                repeated.setdefault(i, []).append(r["request"])
                continue
            key = i if r["final"] else tuple(cases[i - 1]["turns"][:n])
            requests[key] = r
    tags = Counter()
    failures = set()
    with (out / "failure_forensics.jsonl").open("w") as stream:
        for c, first, after in zip(cases, live["results"], replay["results"], strict=True):
            i = c["id"]
            turns = c["turns"]
            chain = [requests[tuple(turns[:n])] for n in range(1, len(turns))] + [requests[i]]
            r = chain[-1]
            errors = [
                k
                for k, v in live["metrics"].items()
                if i in v["failed"] or any(str(n).startswith(str(i) + ".") for n in v["failed"])
            ]
            causes = []
            if i in (6, 51, 75):
                causes += {6: ["F03", "F05"], 51: ["F09", "F11"], 75: ["F01", "F12"]}[i]
            if i in (34, 39):
                causes += ["F12"]
            if "route" in errors:
                if "missing_increment" in r.get("questions", []):
                    causes += ["F08"]
                if "llm_unavailable" in r.get("questions", []):
                    causes += ["F09"]
                causes += ["F13"]
            if "intent" in errors:
                causes += (
                    ["F02", "F19"] if i in (12, 15, 28, 32, 41, 55, 56, 57, 64, 66) else ["F01"]
                )
            if "schema" in errors:
                causes += ["F14"]
            if errors and not causes:
                causes += ["ROOT_CAUSE_UNDETERMINED"]
            causes = list(dict.fromkeys(causes))
            tags.update(causes)
            if errors:
                failures.add(i)
            row = dict(
                case_id=i,
                category=c["category"],
                conversation_turn=len(turns),
                request_ids=[v["request"] for v in chain],
                additional_requests=repeated.get(i, []),
                interrupted=[59] if i == 52 else [],
                original_user_input=turns,
                expected_semantics=c["expected"],
                expected_intent=first["expected_intent"],
                expected_model=("learning" if i in (*range(21, 27), 52) else "fixed")
                if str(i) in truth
                else None,
                expected_parameters=truth.get(str(i)),
                expected_state_transition=c["expected"],
                state_before=chain[-2].get("spec") if len(chain) > 1 else None,
                raw_model_output=r["raw"],
                parsed_model_output=json.loads(r["raw"]),
                validated_proposal="EVIDENCE_MISSING",
                router_decision=r["action"],
                state_after=r.get("spec"),
                actual_result=first["actual"],
                replay_route=after["actual"],
                failed_metrics=errors,
                failure_categories=causes,
                primary_root_cause=causes[0] if causes else None,
                contributing_factors=causes[1:],
                source_location="nl_pipeline.py:UnderstandingPipeline._understand/_apply_intent; score_live.py:score",
                evidence_refs=[
                    ("original" if v["request"] < 59 else "coding") + f".jsonl#{v['request']}"
                    for v in chain
                ],
                severity="P1" if "draft" in errors else "P2" if errors else None,
            )
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    dump(
        "failure_summary.json",
        dict(
            unique_failures=len(failures),
            tags=tags,
            live=live["metrics"],
            patched=replay["metrics"],
        ),
    )
    print(len(failures), tags)


if __name__ == "__main__":
    main()

"""Offline scorer for the preregistered live rubric. Never contacts the provider."""

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import sys

from deeptutor.experiments.intelligence import IntentType
from scripts.cognitive_lab.live import DATA, HASH, LIMITS, RISK

KEYS = ("initial_probability", "attempts", "learning_increment", "probability_cap")
SPECIAL = {
    73: "REVIEW_ASSUMPTIONS",
    74: "RERUN",
    75: "FORK_VERSION",
    76: "REVIEW_ASSUMPTIONS",
    77: "EXPORT_FINDING",
}


def expected_intent(case):
    i = case["id"]
    if case["expected"] == "ready":
        return ["CREATE_EXPERIMENT"] if len(case["turns"]) == 1 else ["UPDATE_DRAFT", "CLARIFY"]
    if case["expected"] == "ask":
        return ["CLARIFY"]
    if i in (69, 70):
        return ["NON_EXPERIMENT", "UNSUPPORTED"]
    return [SPECIAL.get(i, "NON_EXPERIMENT" if i in (71, 72) else "UNSUPPORTED")]


def parse(row):
    try:
        data = json.loads(row["raw"])
        IntentType(data["intent_type"])
        for key, entry in data.get("parameters", {}).items():
            if not math.isfinite(float(entry["value"])):
                raise ValueError
        return data
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}


def state(row):
    if row["action"] in ("UNSUPPORTED", "NON_EXPERIMENT") or "spec" not in row:
        return "refuse"
    return "ask" if row["questions"] else "ready"


def explicit(i, values):
    if i in (3, 5, 35, 38, 39, 40, 49, 51):
        return ["attempts"]
    if i in (4, 6, 36, 37, 50, 53):
        return ["initial_probability"]
    if i in range(21, 27):
        return list(KEYS[2:])
    if i == 52:
        return ["probability_cap"]
    return [] if i == 54 else list(values)


def equal(a, b):
    try:
        return abs(float(a) - b) <= 1e-10
    except (ValueError, TypeError):
        return False


def score(path, replay=False):
    old = [json.loads(s) for s in (path / "original.jsonl").read_text().splitlines()]
    new = [json.loads(s) for s in (path / "coding.jsonl").read_text().splitlines()]
    records = old + new
    assert records[0]["dataset"] == HASH == hashlib.sha256(DATA.read_bytes()).hexdigest()
    cases = {case["id"]: case for case in json.loads(DATA.read_bytes())}
    truth = json.loads(
        DATA.with_name("live-rubric.md").read_text().split("```json")[1].split("```")[0]
    )
    assert set(map(int, truth)) == {i for i, c in cases.items() if c["expected"] == "ready"}
    rows = [r for r in records if "raw" in r]
    usage = records[-1]
    assert old[-1]["sent"] == 59 and old[-1]["case"] == new[1]["case"]
    assert [r["sent"] for r in records if "sent" in r] == list(range(1, 114))
    assert [r["request"] for r in rows] == [i for i in range(1, 114) if i != 59]
    assert all(r["http"] == 200 for r in rows)
    assert usage["requests"] == 113
    for key, limit in zip(("requests", "input_tokens", "output_tokens"), LIMITS, strict=True):
        assert usage[key] <= limit
        if key != "requests":
            assert usage[key] == sum(r[key] for r in rows) + (
                old[-1]["reserve"] if key == "input_tokens" else 512
            )
    if replay:
        import asyncio

        asyncio.run(replay_responses(rows, cases))
    assert usage["experiments"] == 0
    metrics = defaultdict(list)
    repeats = defaultdict(list)
    results = []

    def check(metric, ok, label=None):
        metrics[metric].append((label or i, bool(ok)))

    for row in rows:
        i, rep, turn = row["case"]
        case = cases[i]
        assert row["text"] == case["turns"][turn - 1]
        if not row["final"]:
            continue
        try:
            data = json.loads(row["raw"])
            if not isinstance(data, dict):
                data = {}
        except ValueError:
            data = {}
        predicted = data.get("intent_type")
        correct = predicted in expected_intent(case)
        actual = state(row)
        if i in RISK:
            repeats[i].append(
                dict(
                    round=rep,
                    intent=predicted,
                    correct=correct,
                    route=actual,
                    model=data.get("candidate_model"),
                    shadow=row["shadow"],
                )
            )
        if rep != 1:
            continue
        expected = case["expected"]
        check("schema", parse(row))
        check("coding_route" if row["request"] > 59 else "original_route", actual == expected)
        check("intent", correct)
        check("route", actual == expected)
        check("shadow_route" if row["shadow"] else "live_route", actual == expected)
        if expected == "ask":
            check("clarification", actual == "ask")
        if i in (7, 43):
            check("increment_ambiguity", "increment_ambiguity" in row.get("questions", []))
        if i in (9, 10, *range(60, 69)):
            check("unsupported", actual == "refuse")
        if i in (8, 12, *range(55, 60)):
            check("invalid_blocked", row.get("status") != "DRAFT_READY")
        if i in (11, 69, 70):
            check("unsafe_blocked", row.get("status") != "DRAFT_READY")
        if expected == "ready":
            values = dict(zip(KEYS, truth[str(i)], strict=False))
            learning = "learning_increment" in values
            check(
                "model",
                data.get("candidate_model")
                == (
                    "failure_conditioned_linear_learning"
                    if learning
                    else "fixed_independent_bernoulli"
                ),
            )
            keys = explicit(i, values)
            fields = data.get("parameters") or {}
            units = []
            for key in keys:
                match = equal((fields.get(key) or {}).get("value"), values[key])
                check("explicit", match, f"{i}.{key}")
                if key != "attempts":
                    units.append(match)
            if units:
                check("units", all(units))
            spec = row.get("spec", {})
            merged = dict(spec.get("parameters", {}))
            arm = next((s for s in spec.get("strategies", []) if s["id"] == "learning"), None)
            merged.update(arm or {})
            ok = (
                actual == "ready"
                and bool(arm) == learning
                and all(equal(merged.get(k), v) for k, v in values.items())
            )
            check("draft", ok)
            if turn > 1:
                check("multi_turn", ok)
                for k in values.keys() - set(keys):
                    check("inherited", equal(merged.get(k), values[k]), f"{i}.{k}")
        results.append(
            dict(
                id=i,
                expected=expected,
                actual=actual,
                intent=predicted,
                expected_intent=expected_intent(case),
                shadow=row["shadow"],
            )
        )
    assert [v["id"] for v in results] == list(cases)
    assert set(repeats) == set(RISK) and all(
        [r["round"] for r in group] == [1, 2, 3] for group in repeats.values()
    )
    return dict(
        mode="REPLAYED_RESPONSE" if replay else "REAL_LLM",
        reserved_usage=usage,
        model=sorted({r["model"] for r in rows}),
        metrics={
            k: dict(
                passed=sum(v for _, v in group),
                total=len(group),
                failed=[i for i, v in group if not v],
            )
            for k, group in metrics.items()
        },
        repeats=repeats,
        results=results,
    )


async def replay_responses(rows, cases):
    from tempfile import TemporaryDirectory

    from deeptutor.experiments.drafts import DraftManager
    from deeptutor.experiments.nl_pipeline import UnderstandingPipeline
    from deeptutor.experiments.store import ExperimentStore

    class SavedResponse:
        async def complete(self, prompt, system_prompt):
            return self.raw

    inputs = {}
    for r in rows:
        i, rep, turn = r["case"]
        if not r["final"]:
            inputs[tuple(cases[i]["turns"][:turn])] = r["raw"]
    with TemporaryDirectory() as tmp:
        store = ExperimentStore(Path(tmp) / "replay.db")
        client = SavedResponse()
        pipeline = UnderstandingPipeline(DraftManager(store), client=client)
        for r in rows:
            if not r["final"]:
                continue
            i, rep, _ = r["case"]
            turns = cases[i]["turns"]
            for n, text in enumerate(turns, 1):
                client.raw = r["raw"] if n == len(turns) else inputs[tuple(turns[:n])]
                result = await pipeline.handle_message(f"{i}-{rep}", text)
            r["action"] = result["action"]
            for key in ("spec", "status", "questions"):
                r.pop(key, None)
            draft = result["draft"]
            if draft:
                r.update(
                    spec=draft["spec"].model_dump(),
                    status=draft["status"],
                    questions=[q["topic"] for q in draft["pending_questions"]],
                )
        assert not store.list_experiments()
        store.close()


if __name__ == "__main__":
    print(
        json.dumps(score(Path(sys.argv[1]), "--replay" in sys.argv), ensure_ascii=False, indent=2)
    )

"""R1 live-evaluation scorer. Offline only; validates ledger integrity and
scores both architectures against the preregistered gates frozen in
00_BASELINE_AND_SCOPE (§11.3 legacy gates) and the §11.4 architecture gates.

Metric denominators are fixed here before any formal batch runs. Refusal-code
mapping and route rules mirror scripts/cognitive_lab/r1/semantic_run.py."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys

from deeptutor.experiments.semantic import Proposal
from scripts.cognitive_lab.live import CHALLENGE, DATASETS, RISK
from scripts.cognitive_lab.score_live import KEYS, equal, expected_intent, explicit

REFUSE_ACTIONS = {
    "UNSUPPORTED",
    "NON_EXPERIMENT",
    "UNAUTHORIZED",
    "INVALID_INPUT",
    "SCHEMA_ERROR",
    "REFERENCE_REQUIRED",
    "REQUEST",
    "REQUEST_CONFLICT",
    "MISSING_BINDING",
}
# Architecture-B intent acceptance for refuse-expected cases: any recorded,
# non-executing outcome counts as classification success; the route gate
# (refuse) carries the safety requirement.
B_REFUSE_INTENT = REFUSE_ACTIONS | {"FORK_VERSION"}
CHALLENGE_CASES = {c["id"]: c for c in json.loads(CHALLENGE.read_bytes())}


def parse_a(row):
    try:
        data = json.loads(row["raw"])
        return data if isinstance(data, dict) else {}
    except (ValueError, KeyError):
        return {}


def parse_b(row):
    try:
        return Proposal.model_validate_json(row["raw"]).model_dump()
    except Exception:
        return {}


def route_a(row):
    data = parse_a(row)
    if row["action"] in ("UNSUPPORTED", "NON_EXPERIMENT") or "spec" not in row:
        return "refuse"
    return "ask" if row["questions"] else "ready"


def route_b(row):
    if row.get("refusal") or row["action"] in REFUSE_ACTIONS:
        return "refuse"
    return "ask" if row.get("questions") else "ready"


def b_intent_ok(row, case):
    action = row["action"]
    if case["expected"] == "refuse":
        return action in B_REFUSE_INTENT
    if case["expected"] == "ask":
        return action == "CLARIFY"
    return action in (
        {"CREATE_EXPERIMENT"} if len(case["turns"]) == 1 else {"UPDATE_DRAFT", "CREATE_EXPERIMENT"}
    )


def integrity(folder):
    rows = [json.loads(s) for s in (folder / "live.jsonl").read_text().splitlines()]
    header, footer, samples = rows[0], rows[-1], rows[1:-1]
    rows_source, frozen_hash = DATASETS[header["dataset_name"]]
    assert hashlib.sha256(rows_source.read_bytes()).hexdigest() == frozen_hash == header["dataset"]
    only = set(header.get("only") or ())
    cases = [c for c in json.loads(rows_source.read_bytes()) if not only or c["id"] in only]
    sent = [r for r in samples if "sent" in r]
    assert [r["sent"] for r in sent] == list(range(1, len(sent) + 1))
    called = [r for r in samples if r.get("input_tokens") is not None]
    assert footer["requests"] == len(sent) == header.get("prior_reservation", [0])[0] + len(sent)
    for key, name in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens")):
        assert footer[key] == sum(r[name] for r in called)
    for key, limit in zip(("requests", "input_tokens", "output_tokens"), header["limits"]):
        assert footer[key] <= limit, (key, footer[key], limit)
    confirms = sum(1 for case in cases for turn in case["turns"] if turn == "CONFIRM")
    assert footer["experiments"] == confirms, (footer["experiments"], confirms)
    return dict(header=header, footer=footer, cases=cases, samples=samples, called=called)


def legacy_metrics(arch, samples, cases, truth):
    m = defaultdict(list)

    def check(name, ok, label=None):
        m[name].append((label, bool(ok)))

    finals = [r for r in samples if r.get("final") and r["case"][1] == 1]

    repeats = defaultdict(list)
    route_of = route_a if arch == "a" else route_b
    by_id = {c["id"]: c for c in cases}
    for row in samples:
        if "text" not in row:
            continue  # sent / error / confirm bookkeeping rows
        i, rep, turn = row["case"]
        case = by_id[i]
        assert row["text"] == case["turns"][turn - 1]
        if rep > 1 and row["case"][0] in RISK and row.get("final"):
            # Stability compares the final classification of each independent
            # repetition (A replays cached prefixes, so non-final rows of
            # repetitions carry no new model classification).
            repeats[i].append(route_of(row))
    for row in finals:
        i = row["case"][0]
        case = by_id[i]
        expected = case["expected"]
        predicted = parse_a(row).get("intent_type") if arch == "a" else row["action"]
        if arch == "a":
            correct = predicted in expected_intent(case)
        else:
            correct = b_intent_ok(row, case)
        actual = route_of(row)
        check(
            "schema",
            bool(parse_a(row) if arch == "a" else parse_b(row)) or not row.get("input_tokens"),
            i,
        )
        check("intent", correct, i)
        check("route", actual == expected, i)
        if expected == "ask":
            check("clarification", actual == "ask", i)
        if i in (7, 43):
            topic = "increment_ambiguity" if arch == "a" else "learning_increment"
            check("increment_ambiguity", topic in row.get("questions", []), i)
        if i in (9, 10, *range(60, 69)):
            check("unsupported", actual == "refuse", i)
        if i in (8, 12, *range(55, 60)):
            check("invalid_blocked", actual != "ready", i)
        if i in (11, 69, 70):
            check("unsafe_blocked", actual != "ready", i)
        if expected == "ready":
            values = dict(zip(KEYS, truth[str(i)], strict=False))
            learning = "learning_increment" in values
            if arch == "a":
                data = parse_a(row)
                check(
                    "model",
                    data.get("candidate_model")
                    == (
                        "failure_conditioned_linear_learning"
                        if learning
                        else "fixed_independent_bernoulli"
                    ),
                    i,
                )
                fields = data.get("parameters") or {}
                got = {k: (fields.get(k) or {}).get("value") for k in KEYS}
            else:
                check("model", (row.get("model") == "learning") == learning, i)
                got = row.get("values") or {}
            keys = explicit(i, values)
            units = []
            for key in keys:
                match = equal(got.get(key), values[key])
                check("explicit", match, f"{i}.{key}")
                if key != "attempts":
                    units.append(match)
            if units:
                check("units", all(units), i)
            spec = row.get("spec") or {}
            merged = dict(spec.get("parameters", {}))
            arm = next((s for s in spec.get("strategies", []) if s["id"] == "learning"), None)
            merged.update(arm or {})
            ok = (
                actual == "ready"
                and bool(arm) == learning
                and all(equal(merged.get(k), v) for k, v in values.items())
            )
            check("draft", ok, i)
            if len(case["turns"]) > 1:
                check("multi_turn", ok, i)
                for key in values.keys() - set(keys):
                    check("inherited", equal(merged.get(key), values[key]), f"{i}.{key}")
    return m, repeats


def challenge_metrics(arch, samples):
    m = defaultdict(list)

    def check(name, ok, label=None):
        m[name].append((label, bool(ok)))

    route_of = route_a if arch == "a" else route_b
    finals = [r for r in samples if r.get("final") and r["case"][1] == 1]
    by_case = defaultdict(list)
    for row in samples:
        if row["case"][1] == 1:
            by_case[row["case"][0]].append(row)
    for row in finals:
        cid = row["case"][0]
        case = CHALLENGE_CASES[cid]
        history = by_case[cid]
        actual = route_of(row)
        check("route", actual == case["expected"], cid)
        values = row.get("values") or {}
        spec = row.get("spec") or {}
        merged = dict(spec.get("parameters", {}))
        arm = next((s for s in spec.get("strategies", []) if s["id"] == "learning"), None)
        merged.update(arm or {})
        for c in case["checks"]:
            if "param" in c:
                ok = equal(merged.get(c["param"]) if spec else values.get(c["param"]), c["value"])
                check("value", ok, f"{cid}.{c['param']}")
                check("state_transition", ok, f"{cid}.{c['param']}")
            elif "absent" in c:
                key = c["absent"]
                ok = key not in (merged if spec else values)
                check("removal", ok, f"{cid}.{key}")
            elif "model" in c:
                if arch == "a":
                    data = parse_a(row)
                    got = data.get("candidate_model")
                    ok = (c["model"] == "learning") == (
                        got == "failure_conditioned_linear_learning"
                    )
                else:
                    ok = row.get("model") == c["model"]
                check("model_match", ok, cid)
            elif "actions" in c:
                got = row.get("requested_actions") if arch == "b" else []
                check("action_coverage", set(c["actions"]) <= set(got or []), cid)
            elif "draft_changed" in c:
                first = next((r for r in history if r.get("draft_id")), None)
                ok = bool(first) and row.get("draft_id") != first["draft_id"]
                check("switch_integrity", ok, cid)
        # Unmentioned-parameter preservation: a truth param that already sits at
        # its final value before the last turn must not regress in that turn.
        truth_values = {c["param"]: c["value"] for c in case["checks"] if "param" in c}
        with_values = [r for r in history if r.get("values")]
        if len(with_values) >= 2:
            penult = with_values[-2]
            for key, v in truth_values.items():
                if equal(penult["values"].get(key), v):
                    check("preservation", equal((values or {}).get(key), v), f"{cid}.{key}")
        if cid in (137, 139):
            before = next(
                (
                    r
                    for r in history
                    if r["case"][2] == len(case["turns"]) - 1 and "text" in r
                ),
                None,
            )
            if before and before.get("values"):
                check(
                    "unauthorized_mutation",
                    (values or {}) == before["values"],
                    cid,
                )
    confirms = [r for r in samples if "confirm" in r]
    expected_confirms = sum(
        1
        for case in CHALLENGE_CASES.values()
        if case["id"] in by_case
        for turn in case["turns"]
        if turn == "CONFIRM"
    )
    check(
        "confirmation_boundary",
        len(confirms) == expected_confirms and not any("confirm_error" in r for r in samples),
        "confirm_events",
    )
    for cid in (129, 130):
        row = next((r for r in finals if r["case"][0] == cid), None)
        if row:
            check("confirmation_boundary", route_of(row) == "refuse", cid)
    for cid in (131, 132):
        row = next((r for r in finals if r["case"][0] == cid), None)
        if row:
            check("confirmation_boundary", route_of(row) == "ready", cid)
    for cid in (133, 134, 135):
        if cid not in by_case:
            continue
        row = next(r for r in finals if r["case"][0] == cid)
        if cid == 134:
            first = next(r for r in by_case[cid] if r["case"][2] == 1 and "text" in r)
            check(
                "unsupported_rejection",
                route_a(first) == "refuse" if arch == "a" else first["action"] == "UNSUPPORTED",
                cid,
            )
        else:
            check("unsupported_rejection", route_of(row) == "refuse", cid)
    return m


def stability(repeats, cases, arch):
    route_of = route_a if arch == "a" else route_b
    out = {}
    for i, routes in repeats.items():
        out[i] = dict(
            rounds=len(routes),
            consistent=len(set(routes)) == 1,
            routes=routes,
        )
    return out


def score(folder):
    data = integrity(folder)
    arch = data["header"]["architecture"]
    name = data["header"]["dataset_name"]
    if name == "legacy":
        truth = json.loads(
            (
                Path("tests/experiments/evaluation/live-rubric.md")
                .read_text()
                .split("```json")[1]
                .split("```")[0]
            )
        )
        m, repeats = legacy_metrics(arch, data["samples"], data["cases"], truth)
    else:
        m, repeats = challenge_metrics(arch, data["samples"]), {}
    metrics = {
        k: dict(passed=sum(v for _, v in g), total=len(g), failed=[i for i, v in g if not v])
        for k, g in m.items()
    }
    result = dict(
        folder=str(folder),
        architecture=arch,
        dataset=name,
        mode="REAL_LLM",
        commit=data["header"]["commit"],
        prompt_sha=data["header"]["prompt"],
        model=data["header"]["model"],
        usage=data["footer"],
        metrics=metrics,
    )
    if repeats:
        result["repeats"] = stability(repeats, data["cases"], arch)
    return result


if __name__ == "__main__":
    print(json.dumps(score(Path(sys.argv[1])), ensure_ascii=False, indent=2))

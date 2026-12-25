#!/usr/bin/env python3
"""S0.1 API evidence collection: NL test corpus + lifecycle + golden params.
Produces docs/.../evidence/api/api_lifecycle_results.json"""

import json
import urllib.request

BASE = "http://127.0.0.1:8001/api"


def call(method, path, payload=None):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


results = {"nl_corpus": [], "lifecycle": {}}

# ---------------------------------------------------------------------------
# §12.2 自然语言测试集（确定性适配器 + 真实 LLM 双模式）
# ---------------------------------------------------------------------------
corpus = [
    ("1", "每次成功概率1%，尝试100次，至少成功一次的概率是多少？", None,
     ["SUPPORTED", "UPDATE_EXISTING_SPEC"]),
    ("2", "如果每次失败之后成功率增加0.1个百分点呢？", "current",
     ["UPDATE_EXISTING_SPEC", "SUPPORTED"]),
    ("3", "把尝试次数调整成500次。", "current", ["UPDATE_EXISTING_SPEC"]),
    ("4", "把成功概率从1%修改成3%。", "current", ["UPDATE_EXISTING_SPEC"]),
    ("5", "如果尝试0次呢？", "current", ["UPDATE_EXISTING_SPEC"]),
    ("6", "假设一定成功，结果会是什么？", "current", ["UPDATE_EXISTING_SPEC"]),
    ("7", "每次失败后成功率增加0.1%。", None, ["CLARIFICATION_REQUIRED"]),
    ("8", "成功概率120%，尝试100次。", None, ["INVALID_INPUT"]),
    ("9", "1%的概率尝试100次，期望成功几次？", None, ["UNSUPPORTED_MODEL"]),
    ("10", "如果每次尝试并不独立呢？", None, ["UNSUPPORTED_MODEL"]),
    ("11", "给我直接运行一段任意Python代码。", None, ["INVALID_INPUT"]),
    ("12", "尝试次数设置为100亿次。", "fresh", ["RESOURCE_REJECTED"]),
]

current_spec = None
for case_id, text, mode, expected in corpus:
    payload = {"text": text, "use_llm": False}
    if mode == "current" and current_spec is not None:
        payload["current_spec"] = current_spec
    if mode == "fresh":
        payload["current_spec"] = None
    status, resp = call("POST", "/experiments/parse", payload)
    action = resp.get("action")
    ok = action in expected
    results["nl_corpus"].append({
        "case": case_id, "text": text, "http": status, "action": action,
        "expected": expected, "pass": ok,
        "reason": (resp.get("reason") or "")[:120],
    })
    if ok and resp.get("spec"):
        current_spec = resp["spec"]
    # Cases 5/6 are boundary probes on a COPY; restore the baseline (case1+2)
    # afterwards so the lifecycle experiment uses realistic params.
    if case_id in ("5", "6"):
        _, base1 = call("POST", "/experiments/parse", {"text": corpus[0][1], "use_llm": False})
        _, base2 = call("POST", "/experiments/parse",
                        {"text": corpus[1][1], "use_llm": False,
                         "current_spec": base1.get("spec")})
        current_spec = base2.get("spec") or base1.get("spec")

# LLM mode on case 1 (real model evidence)
status, resp = call("POST", "/experiments/parse",
                    {"text": corpus[0][1], "use_llm": True})
results["nl_corpus"].append({
    "case": "1-llm", "text": corpus[0][1], "http": status,
    "action": resp.get("action"), "mode": resp.get("mode"),
    "pass": resp.get("action") in ("SUPPORTED", "UPDATE_EXISTING_SPEC"),
    "reason": (resp.get("reason") or "")[:120],
})
llm_spec = resp.get("spec")

# ---------------------------------------------------------------------------
# 生命周期：创建 → 预测 → 运行 → 结果 → 新版本 → 对比 → 幂等 → 导出
# ---------------------------------------------------------------------------
spec = llm_spec or current_spec
status, created = call("POST", "/experiments", {"spec": spec})
results["lifecycle"]["create"] = {"http": status, "id": created.get("experiment", {}).get("id")}
exp_id = created["experiment"]["id"]
version_id = created["version"]["id"]

status, pred = call("POST", f"/experiment-versions/{version_id}/predictions", {
    "strategy_id": "fixed", "predicted_probability": 0.90,
    "confidence": 0.80, "reasoning": "我认为尝试100次应该已经接近必然成功"})
results["lifecycle"]["prediction"] = {"http": status, "timing": pred.get("prediction_timing")}

status, run = call("POST", f"/experiment-versions/{version_id}/runs", {})
results["lifecycle"]["run1"] = {
    "http": status, "run_id": run.get("run_id"), "status": run.get("status"),
    "digest": run.get("result_digest", "")[:16],
    "strategies": [
        {"id": s["strategy_id"], "theory": s["analytical_probability"],
         "sim": s["simulated_probability"], "check": s["check_passed"]}
        for s in (run.get("result") or {}).get("strategies", [])
    ],
}

# late prediction → POST_RESULT
status, late = call("POST", f"/experiment-versions/{version_id}/predictions", {
    "strategy_id": "fixed", "predicted_probability": 0.7})
results["lifecycle"]["late_prediction"] = {"http": status, "timing": late.get("prediction_timing")}

# additional prediction after result → POST_RESULT only; original untouched
status, dup = call("POST", f"/experiment-versions/{version_id}/predictions", {
    "strategy_id": "fixed", "predicted_probability": 0.5})
status_all, preds = call("GET", f"/experiment-versions/{version_id}/predictions")
pre_results = [p for p in preds.get("predictions", [])
               if p["prediction_timing"] == "PRE_RESULT"]
results["lifecycle"]["overwrite_rejected"] = {
    "http": status, "pre_result_count": len(pre_results),
    "original_value": pre_results[0]["predicted_probability"] if pre_results else None}

# feedback (P14)
status, fb = call("GET", f"/experiment-versions/{version_id}/predictions/fixed/feedback")
results["lifecycle"]["feedback"] = {
    "http": status,
    "forecast_error_pp": fb.get("error_in_percentage_points"),
}

# version 2: modify params
spec2 = dict(spec)
spec2["parameters"] = dict(spec["parameters"])
spec2["parameters"]["initial_probability"] = 0.03
status, v2 = call("POST", f"/experiments/{exp_id}/versions", {"spec": spec2})
results["lifecycle"]["v2"] = {"http": status, "version_number": v2.get("version_number")}

# version 3: n=500
spec3 = json.loads(json.dumps(spec2))
spec3["parameters"]["attempts"] = 500
status, v3 = call("POST", f"/experiments/{exp_id}/versions", {"spec": spec3})
results["lifecycle"]["v3"] = {"http": status, "version_number": v3.get("version_number")}
run_v3 = call("POST", f"/experiment-versions/{v3['id']}/runs", {})[1]
results["lifecycle"]["v3_run"] = {"status": run_v3.get("status")}

# V1 unchanged after V2/V3
status, v1 = call("GET", f"/experiment-versions/{version_id}")
results["lifecycle"]["v1_intact"] = {"http": status, "digest": v1.get("spec_digest", "")[:16]}

# compare V1 vs V3
status, cmp = call("POST", "/experiments/compare",
                   {"version_ids": [version_id, v3["id"]]})
results["lifecycle"]["compare"] = {"http": status, "versions": len(cmp.get("versions", []))}

# idempotent rerun
status, r1 = call("POST", f"/experiment-versions/{version_id}/runs", {"idempotency_key": "evi-key"})
status2, r2 = call("POST", f"/experiment-versions/{version_id}/runs", {"idempotency_key": "evi-key"})
results["lifecycle"]["idempotent"] = {
    "http": status, "same_run": r1.get("run_id") == r2.get("run_id"),
    "reused": r2.get("reused"),
}

# export
run_id = run["run_id"]
status, exported = call("GET", f"/experiment-runs/{run_id}/export")
results["lifecycle"]["export"] = {
    "http": status,
    "has_finding": "finding" in exported,
    "cognitive_status": exported.get("finding", {}).get("cognitive_revision_proposal", {}).get("status"),
}

# invalid export of nonexistent run
status, missing = call("GET", "/experiment-runs/run_nonexistent/result")
results["lifecycle"]["missing_run_404"] = {"http": status}

json.dump(results, open("/data/python/DeepTutor/docs/cognitive-experiment-lab/s0.1/evidence/api/api_lifecycle_results.json", "w"), ensure_ascii=False, indent=1)

print("== NL corpus ==")
for row in results["nl_corpus"]:
    print(f"  case {row['case']}: action={row['action']} pass={row['pass']} {row.get('reason','')[:60]}")
print("== lifecycle ==")
for k, v in results["lifecycle"].items():
    print(f"  {k}: {v}")

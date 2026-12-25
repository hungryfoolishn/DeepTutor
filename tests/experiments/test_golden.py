"""S0.1 backend golden tests: numerical correctness, parameter validation,
lifecycle, predictions and reproducibility (G01-G46 backend subset).

Run: .venv-s01/bin/python -m pytest tests/experiments -v
"""

from __future__ import annotations

import math

from pydantic import ValidationError
import pytest

from deeptutor.experiments.engine import (
    analytical_fixed,
    analytical_learning,
    run_experiment,
    wilson_ci,
)
from deeptutor.experiments.models import (
    ExperimentSpec,
    ProbabilityParameters,
    StrategySpec,
)
from deeptutor.experiments.service import ExperimentError, ExperimentService


def make_spec(**overrides) -> ExperimentSpec:
    params = {
        "initial_probability": 0.01,
        "attempts": 100,
        "simulations": 1000,
        "seed": 42,
    }
    params.update(overrides.get("parameters", {}))
    strategies = overrides.get("strategies") or [
        {"id": "fixed", "learning_increment": 0.0},
    ]
    return ExperimentSpec(
        experiment_type="repeated_probability",
        title=overrides.get("title", "test"),
        question=overrides.get("question", "q?"),
        hypothesis="h",
        assumptions=["a"],
        parameters=ProbabilityParameters(**params),
        strategies=[StrategySpec(**s) for s in strategies],
    )


# ---------------------------------------------------------------------------
# 数学正确性 G01-G12
# ---------------------------------------------------------------------------


class TestGoldenMath:
    def test_g01_p0(self):
        assert analytical_fixed(0.0, 100) == 0.0

    def test_g02_p1_n1(self):
        assert analytical_fixed(1.0, 1) == 1.0

    def test_g03_p1_n0(self):
        assert analytical_fixed(1.0, 0) == 0.0

    def test_g04_p001_n1(self):
        assert analytical_fixed(0.01, 1) == 0.01

    def test_g05_p001_n100(self):
        assert abs(analytical_fixed(0.01, 100) - 0.6339676587267707) <= 1e-10

    def test_g06_p05_n2(self):
        assert analytical_fixed(0.5, 2) == 0.75

    def test_g07_p01_n10(self):
        assert abs(analytical_fixed(0.1, 10) - 0.6513215599) <= 1e-9

    def test_g08_delta0_equals_fixed(self):
        a = analytical_fixed(0.01, 100)
        assert abs(analytical_learning(0.01, 100, 0.0, 0.1) - a) <= 1e-12

    def test_g09_cap_p0_equals_fixed(self):
        a = analytical_fixed(0.01, 100)
        assert abs(analytical_learning(0.01, 100, 0.001, 0.01) - a) <= 1e-12

    def test_g10_learning_default(self):
        assert abs(analytical_learning(0.01, 100, 0.001, 0.1) - 0.9978263052012685) <= 1e-10

    def test_g11_tiny_probability_stable(self):
        value = analytical_fixed(1e-12, 1_000_000)
        assert 0.0 < value < 1e-5
        assert not math.isnan(value)

    def test_g12_large_attempts(self):
        value = analytical_fixed(0.01, 10_000)
        assert 0.99 < value <= 1.0

    def test_wilson_ci_bounds(self):
        low, high = wilson_ci(0, 100)
        # Wilson lower bound for 0/100 is 0 in exact arithmetic; accept
        # floating-point dust but require it to be effectively zero.
        assert low <= 1e-12 and high > 0.0
        low, high = wilson_ci(100, 100)
        assert low < 1.0 and high == 1.0


# ---------------------------------------------------------------------------
# 非法参数 G13-G23
# ---------------------------------------------------------------------------


class TestGoldenValidation:
    def test_g13_negative_p(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"initial_probability": -0.1})

    def test_g14_p_gt_1(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"initial_probability": 1.1})

    def test_g15_negative_n(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"attempts": -1})

    def test_g16_zero_simulations(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"simulations": 0})

    def test_g17_negative_delta(self):
        with pytest.raises(ValidationError):
            make_spec(strategies=[{"id": "s", "learning_increment": -0.001}])

    def test_g18_cap_below_p0(self):
        with pytest.raises(ValidationError):
            ProbabilityParameters(initial_probability=0.01, attempts=10, simulations=10, seed=1)
            StrategySpec(id="s", learning_increment=0.5, probability_cap=0.001)

    def test_g19_nan(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"initial_probability": float("nan")})

    def test_g20_infinity(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"initial_probability": float("inf")})

    def test_g21_budget_exceeded(self):
        with pytest.raises(ValidationError):
            make_spec(parameters={"attempts": 10000, "simulations": 1000000})

    def test_g22_unsupported_type(self):
        with pytest.raises(ValidationError):
            ExperimentSpec(
                experiment_type="bogus_type",
                title="t",
                question="q",
                parameters=ProbabilityParameters(
                    initial_probability=0.01, attempts=10, simulations=10, seed=1
                ),
                strategies=[StrategySpec(id="fixed")],
            )

    def test_g23_no_code_injection(self):
        # The spec schema has no field accepting code; extra=forbid rejects it.
        with pytest.raises(ValidationError):
            ExperimentSpec.model_validate(
                {
                    "experiment_type": "repeated_probability",
                    "title": "t",
                    "question": "q",
                    "parameters": {
                        "initial_probability": 0.01,
                        "attempts": 10,
                        "simulations": 10,
                        "seed": 1,
                    },
                    "strategies": [{"id": "fixed", "learning_increment": 0.0}],
                    "code": "import os; os.system('rm -rf /')",
                }
            )


# ---------------------------------------------------------------------------
# 生命周期 G24-G37
# ---------------------------------------------------------------------------


class TestGoldenLifecycle:
    @pytest.fixture()
    def service(self, tmp_path):
        from deeptutor.experiments.store import ExperimentStore

        store = ExperimentStore(tmp_path / "experiments.db")
        yield ExperimentService(store)
        store.close()

    def test_g24_create(self, service):
        out = service.create_experiment(make_spec())
        assert out["experiment"]["id"].startswith("exp_")
        assert out["version"]["version_number"] == 1

    def test_g25_first_run_freezes_v1(self, service):
        out = service.create_experiment(make_spec())
        version = out["version"]
        run = service.create_run(version["id"])
        assert run["status"] == "CREATED"
        assert version["version_number"] == 1

    def test_g26_modify_creates_v2(self, service):
        out = service.create_experiment(make_spec())
        exp_id = out["experiment"]["id"]
        v2 = service.freeze_new_version(exp_id, make_spec(parameters={"attempts": 500}))
        assert v2["version_number"] == 2

    def test_g27_same_params_new_run(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        r1 = service.execute_run(vid)
        r2 = service.execute_run(vid)
        assert r1.run_id != r2.run_id
        assert r2.result is not None

    def test_g28_v1_history_immutable(self, service):
        out = service.create_experiment(make_spec())
        exp_id, v1 = out["experiment"]["id"], out["version"]["id"]
        service.execute_run(v1)
        v2 = service.freeze_new_version(exp_id, make_spec(parameters={"attempts": 500}))
        service.execute_run(v2["id"])
        v1_after = service.get_version(v1)
        assert v1_after["spec_digest"] == out["version"]["spec_digest"]
        runs_v1 = service.list_runs(v1)
        assert len(runs_v1) == 1 and runs_v1[0]["status"] == "SUCCEEDED"

    def test_g29_compare(self, service):
        out = service.create_experiment(make_spec())
        exp_id = out["experiment"]["id"]
        v2 = service.freeze_new_version(exp_id, make_spec(parameters={"attempts": 500}))
        service.execute_run(out["version"]["id"])
        service.execute_run(v2["id"])
        comparison = service.compare_versions([out["version"]["id"], v2["id"]])
        assert len(comparison["versions"]) == 2
        assert comparison["versions"][0]["latest_run_id"]

    def test_g30_same_seed_reproducible(self, service):
        out = service.create_experiment(make_spec(parameters={"seed": 7}))
        vid = out["version"]["id"]
        r1 = service.execute_run(vid)
        r2 = service.execute_run(vid)
        s1 = r1.result.strategies[0]
        s2 = r2.result.strategies[0]
        assert s1.success_count == s2.success_count
        assert s1.result_digest == s2.result_digest

    def test_g31_seed_change_new_version(self, service):
        out = service.create_experiment(make_spec())
        exp_id = out["experiment"]["id"]
        v2 = service.freeze_new_version(exp_id, make_spec(parameters={"seed": 99}))
        assert v2["version_number"] == 2
        assert v2["spec_digest"] != out["version"]["spec_digest"]

    def test_g33_engine_failure_failed_run(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        # Simulate engine failure by corrupting the frozen spec's strategies
        # through a spec the engine cannot execute (zero-length strategies is
        # schema-blocked; use an engine monkeypatch instead).
        from deeptutor.experiments import engine

        original = engine.run_experiment
        engine.run_experiment = lambda spec: (_ for _ in ()).throw(RuntimeError("boom"))
        try:
            with pytest.raises(ExperimentError):
                service.execute_run(vid)
        finally:
            engine.run_experiment = original
        run = service.list_runs(vid)[0]
        assert run["status"] == "FAILED"
        assert service._latest_result_for_version(vid) is None

    def test_g34_idempotent_submit(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        r1 = service.execute_run(vid, idempotency_key="k1")
        r2 = service.execute_run(vid, idempotency_key="k1")
        assert r1.run_id == r2.run_id
        assert r2.reused is True

    def test_g35_concurrent_versions_unique(self, service):
        import concurrent.futures

        out = service.create_experiment(make_spec())
        exp_id = out["experiment"]["id"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(
                    service.freeze_new_version, exp_id, make_spec(parameters={"attempts": 200 + i})
                )
                for i in range(4)
            ]
            numbers = sorted(f.result()["version_number"] for f in futures)
        assert numbers == [2, 3, 4, 5]

    def test_g36_no_fake_result_upload(self, service):
        # The store has no API to attach a result without a completed engine
        # run; results are UNIQUE per run and written only in complete_run.
        from deeptutor.experiments.store import ExperimentStore

        store = service._store
        with pytest.raises(Exception):
            store._conn.execute(
                "INSERT INTO experiment_results (id, run_id, result_json, "
                "result_digest, created_at) VALUES ('x', 'no-such-run', '{}', 'd', 't')"
            )
            store._conn.commit()

    def test_g37_stale_running_recovered(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        run = service.create_run(vid)
        service._store.mark_running(run["id"])
        recovered = service._store.recover_stale_running()
        assert recovered >= 1
        assert service.get_run(run["id"])["status"] == "FAILED"


# ---------------------------------------------------------------------------
# 预测与反馈 G38-G46
# ---------------------------------------------------------------------------


class TestGoldenPredictions:
    @pytest.fixture()
    def service(self, tmp_path):
        from deeptutor.experiments.store import ExperimentStore

        store = ExperimentStore(tmp_path / "experiments.db")
        yield ExperimentService(store)
        store.close()

    def test_g38_g42_prediction_flow(self, service):
        out = service.create_experiment(make_spec(simulations=5000))
        vid = out["version"]["id"]
        pred = service.add_prediction(
            vid,
            {
                "strategy_id": "fixed",
                "predicted_probability": 0.90,
                "confidence": 0.8,
                "reasoning": "尝试100次应该接近必然成功",
            },
        )
        assert pred["prediction_timing"] == "PRE_RESULT"
        service.execute_run(vid)
        feedback = service.prediction_feedback(vid, "fixed")
        assert abs(feedback["analytical_probability"] - 0.6339676587267707) <= 1e-10
        # 90% prediction vs 63.3968% theory → overestimate ~26.6032 pp
        assert abs(feedback["error_in_percentage_points"] - 26.6032) <= 0.01

    def test_g39_skip(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        row = service.skip_prediction(vid, "fixed")
        assert row["prediction_timing"] == "SKIPPED"

    def test_g40_no_overwrite(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        service.add_prediction(vid, {"strategy_id": "fixed", "predicted_probability": 0.9})
        with pytest.raises(ExperimentError) as exc:
            service.add_prediction(vid, {"strategy_id": "fixed", "predicted_probability": 0.5})
        assert exc.value.error_code == "prediction_exists"

    def test_g41_post_result_marked(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        service.execute_run(vid)
        pred = service.add_prediction(vid, {"strategy_id": "fixed", "predicted_probability": 0.7})
        assert pred["prediction_timing"] == "POST_RESULT"

    def test_g43_new_version_no_prediction_inheritance(self, service):
        out = service.create_experiment(make_spec())
        exp_id, v1 = out["experiment"]["id"], out["version"]["id"]
        service.add_prediction(v1, {"strategy_id": "fixed", "predicted_probability": 0.9})
        v2 = service.freeze_new_version(exp_id, make_spec(parameters={"attempts": 500}))
        assert service.list_predictions(v2["id"]) == []

    def test_g44_result_hidden_before_run(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        # No run yet → no result retrievable.
        with pytest.raises(ExperimentError):
            service.prediction_feedback(vid, "fixed")
        assert service._latest_result_for_version(vid) is None

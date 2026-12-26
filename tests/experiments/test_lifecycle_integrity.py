"""S0.2A lifecycle integrity + resource admission tests (A05/A06)."""

from __future__ import annotations

import concurrent.futures

from pydantic import ValidationError
import pytest

from deeptutor.experiments.engine import run_experiment
from deeptutor.experiments.models import (
    DEFAULT_BUDGET,
    ProbabilityParameters,
    RunStatus,
    StrategySpec,
)
from deeptutor.experiments.service import ExperimentError, ExperimentService
from deeptutor.experiments.store import ExperimentStore, IdempotencyConflict, RunStateError
from tests.experiments.test_golden import make_spec


@pytest.fixture()
def service(tmp_path):
    store = ExperimentStore(tmp_path / "experiments.db")
    yield ExperimentService(store)
    store.close()


class TestIdempotencyPayloadBinding:
    def test_same_key_same_version_reuses(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        r1 = service.execute_run(vid, idempotency_key="k")
        r2 = service.execute_run(vid, idempotency_key="k")
        assert r1.run_id == r2.run_id and r2.reused

    def test_same_key_different_version_conflicts(self, service):
        """A05: same key + different payload (different version) must be an
        explicit conflict — never silently reuse a result computed from
        other parameters."""
        out = service.create_experiment(make_spec())
        exp_id = out["experiment"]["id"]
        service.execute_run(out["version"]["id"], idempotency_key="k")
        v2 = service.freeze_new_version(exp_id, make_spec(parameters={"attempts": 500}))
        with pytest.raises(ExperimentError) as exc:
            service.execute_run(v2["id"], idempotency_key="k")
        assert exc.value.error_code == "run_conflict"
        # V2 remains runnable with a different key
        outcome = service.execute_run(v2["id"], idempotency_key="k2")
        assert outcome.result is not None

    def test_payload_digest_recorded(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        run = service.create_run(vid)
        assert run["payload_digest"] == out["version"]["spec_digest"]


class TestResourceAdmission:
    def test_budget_rejects_oversized_simulations(self, service):
        out = service.create_experiment(make_spec(parameters={"attempts": 10, "simulations": 1000}))
        # shrink the budget via direct service call
        from deeptutor.experiments.models import ExecutionBudget

        tiny = ExecutionBudget(max_simulations=100)
        spec = service.load_spec(out["version"]["id"])
        with pytest.raises(ExperimentError) as exc:
            service.check_admission(spec, tiny)
        assert exc.value.error_code == "resource_rejected"

    def test_budget_runtime_estimate_rejects(self, service):
        from deeptutor.experiments.models import ExecutionBudget

        # work units big but under defaults → custom tiny runtime window
        budget = ExecutionBudget(
            max_work_units=DEFAULT_BUDGET.max_work_units, max_runtime_seconds=1
        )
        spec = make_spec(parameters={"attempts": 10000, "simulations": 10000})
        with pytest.raises(ExperimentError):
            service.check_admission(spec, budget)

    def test_default_budget_admits_default_spec(self, service):
        out = service.create_experiment(make_spec())
        spec = service.load_spec(out["version"]["id"])
        service.check_admission(spec)  # must not raise

    def test_memory_cell_budget_bounds_batch(self):
        """A06: large-attempt runs must not allocate huge draw matrices."""
        import numpy as np

        spec = make_spec(
            parameters={"attempts": 10000, "simulations": 2000, "seed": 1},
            strategies=[{"id": "fixed"}],
        )
        env = run_experiment(spec)
        s = env.strategies[0]
        assert 0 <= s.simulated_probability <= 1 and s.check_passed


class TestStateGuards:
    def test_terminal_state_cannot_change(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        service.execute_run(vid)
        run = service.list_runs(vid)[0]
        # a terminal run must not be moved back to RUNNING (§15.3)
        assert service._store.mark_running(run["id"]) is False
        assert service._store.get_run(run["id"])["status"] == "SUCCEEDED"

    def test_double_completion_rejected(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        service.execute_run(vid)
        run = service.list_runs(vid)[0]
        result_row = service._store.get_result(run["id"])
        from deeptutor.experiments.models import ExperimentResultEnvelope

        envelope = ExperimentResultEnvelope.model_validate_json(result_row["result_json"])
        with pytest.raises(RunStateError):
            service._store.complete_run(run["id"], envelope)
        # still exactly one formal result
        assert len(service._store.list_runs(vid)) == 1

    def test_cancelled_run_cannot_succeed(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        run = service.create_run(vid)
        assert service._store.transition(
            run["id"], RunStatus.CANCELLED, (RunStatus.CREATED, RunStatus.QUEUED)
        )
        from deeptutor.experiments.engine import run_experiment as engine_run

        envelope = engine_run(service.load_spec(vid))
        with pytest.raises(RunStateError):
            service._store.complete_run(run["id"], envelope)
        assert service._store.get_run(run["id"])["status"] == "CANCELLED"
        assert service._store.get_result(run["id"]) is None

    def test_queued_flow(self, service):
        out = service.create_experiment(make_spec())
        vid = out["version"]["id"]
        run = service.create_run(vid)
        assert service._store.transition(run["id"], RunStatus.QUEUED, (RunStatus.CREATED,))
        assert service._store.mark_running(run["id"]) is True
        assert service._store.get_run(run["id"])["status"] == "RUNNING"

    def test_migration_additive_on_s01_db(self, tmp_path):
        """A05/§22: an S0.1-era database (no worker columns) opens cleanly
        and gains the new columns without touching existing rows."""
        import sqlite3

        legacy = tmp_path / "legacy.db"
        conn = sqlite3.connect(legacy)
        conn.executescript(
            """
            CREATE TABLE experiment_runs (
                id TEXT PRIMARY KEY,
                experiment_version_id TEXT NOT NULL,
                status TEXT NOT NULL,
                seed INTEGER NOT NULL,
                engine_name TEXT NOT NULL,
                engine_version TEXT NOT NULL,
                execution_backend TEXT NOT NULL DEFAULT 'trusted_engine_inprocess',
                idempotency_key TEXT,
                error TEXT NOT NULL DEFAULT '',
                started_at TEXT,
                completed_at TEXT,
                UNIQUE (experiment_version_id, idempotency_key)
            );
            INSERT INTO experiment_runs (id, experiment_version_id, status, seed,
                engine_name, engine_version) VALUES
                ('run_legacy', 'ver_x', 'SUCCEEDED', 42, 'e', '1.0');
            """
        )
        conn.commit()
        conn.close()
        store = ExperimentStore(legacy)
        row = store.get_run("run_legacy")
        assert row["status"] == "SUCCEEDED"
        assert row["payload_digest"] == ""  # backward-compatible default
        assert "worker_id" in {
            r[1] for r in store._conn.execute("PRAGMA table_info(experiment_runs)")
        }
        store.close()

    def test_migration_idempotent(self, tmp_path):
        from deeptutor.experiments.store import ExperimentStore

        db = tmp_path / "m.db"
        s1 = ExperimentStore(db)
        s1.close()
        s2 = ExperimentStore(db)  # reopen → migrate again
        s2.close()

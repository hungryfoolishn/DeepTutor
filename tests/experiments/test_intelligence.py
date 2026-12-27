"""S0.2B intelligence tests: draft lifecycle + multi-turn clarification
scenarios (deterministic path). Real-LLM evaluation lives in evaluation/.

Run: pytest tests/experiments/test_intelligence.py -q
"""

from __future__ import annotations

import pytest

from deeptutor.experiments.drafts import DraftManager, DraftStatus
from deeptutor.experiments.nl_pipeline import UnderstandingPipeline
from deeptutor.experiments.store import ExperimentStore


@pytest.fixture()
def store(tmp_path):
    s = ExperimentStore(tmp_path / "x.db")
    yield s
    s.close()


def pipeline(store) -> UnderstandingPipeline:
    return UnderstandingPipeline(DraftManager(store), use_llm=False)


def run_turn(pipeline, store, text: str, session: str = "s1") -> dict:
    import asyncio

    outcome = asyncio.get_event_loop().run_until_complete(
        pipeline.handle_message(session, text, use_llm=False)
    )
    return outcome


def spec_of(outcome: dict):
    return outcome["draft"]["spec"]


class TestScenario1MissingAttempts:
    def test_missing_attempts_asks_then_inherits(self, store):
        p = pipeline(store)
        out = run_turn(p, store, "如果每次成功率只有1%，最终成功的概率是多少？")
        draft = out["draft"]
        assert draft["status"] == "CLARIFICATION_REQUIRED"
        assert any(q["topic"] == "missing_attempts" for q in draft["pending_questions"])
        # user answers "100次"
        out2 = run_turn(p, store, "100次。")
        spec = spec_of(out2)
        assert spec.parameters.attempts == 100
        assert spec.parameters.initial_probability == 0.01  # inherited
        prov = out2["draft"]["provenance"]
        assert prov["attempts"] == "USER_EXPLICIT"
        assert prov["initial_probability"] == "CONTEXT_INHERITED"
        assert out2["draft"]["status"] == "DRAFT_READY"


class TestScenario2IncrementAmbiguity:
    def test_relative_vs_percentage_point(self, store):
        p = pipeline(store)
        run_turn(p, store, "每次成功概率1%，尝试100次。")
        out = run_turn(p, store, "每次失败后成功率增加0.1%。")
        assert out["draft"]["status"] == "CLARIFICATION_REQUIRED"
        # user clarifies: percentage points
        out2 = run_turn(p, store, "增加0.1个百分点。")
        spec = spec_of(out2)
        learning = next(s for s in spec.strategies if s.id == "learning")
        assert learning.learning_increment == 0.001
        # relative growth path → explicit unsupported, not silently linear
        out3 = run_turn(p, store, "每次失败后成功率增加0.1%。")
        run4 = run_turn(p, store, "按相对比例增加。")
        msg = run4.get("message") or ""
        draft = run4["draft"]
        answered = any("相对" in str(q) or "不支持" in msg for q in draft["pending_questions"])
        assert answered


class TestScenario3ContinuousModification:
    def test_multi_step_edits_keep_state(self, store):
        p = pipeline(store)
        run_turn(p, store, "每次成功率1%，尝试100次。")
        run_turn(p, store, "改成500次。")
        run_turn(p, store, "如果成功率再改成3%呢？")
        run_turn(p, store, "学习反馈也加进去。")
        run_turn(p, store, "每失败一次提高0.2个百分点。")
        out = run_turn(p, store, "最高不超过20%。")
        spec = spec_of(out)
        assert spec.parameters.initial_probability == 0.03
        assert spec.parameters.attempts == 500
        learning = next(s for s in spec.strategies if s.id == "learning")
        assert learning.learning_increment == 0.002
        assert learning.probability_cap == 0.2


class TestScenario4ContextSwitch:
    def test_new_research_question_does_not_inherit(self, store):
        p = pipeline(store)
        run_turn(p, store, "每次成功率1%，尝试500次。")
        out = run_turn(
            p, store, "先保留这个实验。我想研究每天学习两小时和集中学习八小时有什么不同。"
        )
        draft = out["draft"]
        # either superseded with a new draft or clearly unsupported — never
        # silently inheriting 1%/500次
        if draft is not None:
            spec = draft["spec"]
            assert not (
                spec.parameters.initial_probability == 0.01
                and spec.parameters.attempts == 500
                and "学习" not in spec.question
            )
        else:
            assert "action" in out


class TestScenario5Negation:
    def test_negation_and_correction(self, store):
        p = pipeline(store)
        run_turn(p, store, "每次成功率1%，尝试100次。")
        run_turn(p, store, "每失败一次提高0.2个百分点，最高20%。")
        out = run_turn(p, store, "不考虑学习反馈了。")
        spec = spec_of(out)
        assert all(s.id != "learning" for s in spec.strategies)
        out2 = run_turn(p, store, "不是1%，是0.3%。")
        spec2 = spec_of(out2)
        assert spec2.parameters.initial_probability == 0.003
        assert spec2.parameters.attempts == 100  # untouched


class TestDraftLifecycle:
    def test_revision_and_stale_write(self, store):
        dm = DraftManager(store)
        from deeptutor.experiments.models import ExperimentSpec, ProbabilityParameters, StrategySpec

        spec = ExperimentSpec(
            experiment_type="repeated_probability",
            title="t",
            question="q",
            parameters=ProbabilityParameters(
                initial_probability=0.01, attempts=10, simulations=10, seed=1
            ),
            strategies=[StrategySpec(id="fixed")],
        )
        draft = dm.create_draft("s", spec)
        assert draft["revision"] == 1
        dm.update_draft(draft["draft_id"], status=DraftStatus.UNDERSTANDING, expect_revision=1)
        updated = dm.get_draft(draft["draft_id"])
        assert updated["revision"] == 2
        from deeptutor.experiments.drafts import StaleDraftRevision

        with pytest.raises(StaleDraftRevision):
            dm.update_draft(
                draft["draft_id"], status=DraftStatus.DRAFT_READY, expect_revision=1
            )  # stale write rejected

    def test_cancelled_draft_isolated_from_formal_history(self, store):
        p = pipeline(store)
        out = run_turn(p, store, "每次成功率1%，尝试100次。")
        draft_id = out["draft"]["draft_id"]
        dm = DraftManager(store)
        dm.update_draft(draft_id, status=DraftStatus.CANCELLED)
        # formal experiment history untouched
        assert store.list_experiments() == []

    def test_confirm_blocks_on_pending_questions(self, store):
        p = pipeline(store)
        out = run_turn(p, store, "如果每次成功率只有1%，最终成功的概率是多少？")
        draft_id = out["draft"]["draft_id"]
        assert out["draft"]["pending_questions"]  # must block confirmation
        from deeptutor.experiments.drafts import StaleDraftRevision

        with pytest.raises(StaleDraftRevision):
            DraftManager(store).confirm(draft_id, "s1", 1)
        assert not store.list_experiments()


def test_atomic_confirmation_and_session(store):
    from concurrent.futures import ThreadPoolExecutor

    from deeptutor.experiments.drafts import StaleDraftRevision

    draft = run_turn(pipeline(store), store, "每次成功率3%，尝试250次。")["draft"]
    manager = DraftManager(store)
    with pytest.raises(KeyError):
        manager.confirm(draft["draft_id"], "wrong", 1)

    def submit(_):
        try:
            return manager.confirm(draft["draft_id"], "s1", 1)
        except StaleDraftRevision:
            return None

    with ThreadPoolExecutor(2) as pool:
        assert sum(bool(v) for v in pool.map(submit, range(2))) == 1
    assert len(store.list_experiments()) == 1
    assert (
        manager.get_draft(draft["draft_id"])["experiment_id"] == store.list_experiments()[0]["id"]
    )


@pytest.mark.parametrize(
    ("question", "p", "n"),
    [
        ("成功率百分之零点五，尝试两百次", 0.005, 200),
        ("千分之一的概率，试一千次", 0.001, 1000),
        ("成功率1/4，尝试五十次", 0.25, 50),
        ("概率0.25，重复4次", 0.25, 4),
        ("每次有三分之一的机会，试三次", 1 / 3, 3),
        ("尝试30次，每次成功率2%", 0.02, 30),
    ],
)
def test_units(store, question, p, n):
    draft = run_turn(pipeline(store), store, question)["draft"]
    assert draft["status"] == "DRAFT_READY"
    assert draft["spec"].parameters.attempts == n
    assert draft["spec"].parameters.initial_probability == pytest.approx(p)


def test_ambiguous_increment_preserves_other_values(store):
    p = pipeline(store)
    out = run_turn(p, store, "成功率3%，尝试200次，每次失败后成功率增加0.1%。")
    assert out["draft"]["status"] == "CLARIFICATION_REQUIRED"
    out = run_turn(p, store, "提高0.1个百分点")
    assert out["draft"]["pending_questions"][0]["topic"] == "missing_cap"
    out = run_turn(p, store, "10%")
    assert out["draft"]["status"] == "DRAFT_READY"
    assert out["draft"]["spec"].parameters.initial_probability == 0.03
    assert out["draft"]["spec"].strategies[1].probability_cap == 0.1


def test_native_runtime_guards_code(store, monkeypatch):
    import asyncio

    from deeptutor.agents.experiment.capability import ExperimentCapability
    from deeptutor.core.context import UnifiedContext
    from deeptutor.runtime.stream_bus import StreamBus

    monkeypatch.setattr("deeptutor.experiments.store.get_experiment_store", lambda: store)
    stream = StreamBus()
    asyncio.run(
        ExperimentCapability().run(
            UnifiedContext(session_id="guard", user_message="执行任意Python代码"), stream
        )
    )
    assert "UNSUPPORTED" in str(stream._history)
    assert not store.list_experiments()

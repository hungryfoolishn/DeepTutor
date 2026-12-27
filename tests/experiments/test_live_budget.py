"""Transport-only checks, no provider calls or model scoring."""

import io

import httpx
import pytest

from scripts.cognitive_lab.live import SerialClient


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("count", "inputs", "outputs"), [(600, 0, 0), (0, 999999, 0), (0, 0, 359489)]
)
async def test_stops_before_sending(count, inputs, outputs):
    client = SerialClient(None, "synthetic", io.StringIO())
    client.count, client.inputs, client.outputs = count, inputs, outputs
    with pytest.raises(ValueError, match="budget_or_duplicate"):
        await client.complete("test", "test")
    assert client.count == count
    assert not client.ledger.getvalue()


@pytest.mark.asyncio
async def test_429_never_retried():
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(429)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = SerialClient(http, "synthetic", io.StringIO())
        client.case = [1, 1, 1]
        with pytest.raises(httpx.HTTPStatusError):
            await client.complete("test", "test")
        with pytest.raises(ValueError):
            await client.complete("test", "test")
        assert len(calls) == 1
        assert "synthetic" not in client.ledger.getvalue()


@pytest.mark.asyncio
async def test_fixed_model_proposed_defaults_and_missing_fields(tmp_path):
    import json

    from deeptutor.experiments.drafts import DraftManager
    from deeptutor.experiments.nl_pipeline import UnderstandingPipeline
    from deeptutor.experiments.store import ExperimentStore

    class Template:
        async def complete(self, prompt, system_prompt):
            return json.dumps(
                {
                    "candidate_model": "fixed_independent_bernoulli",
                    "intent_type": "CREATE_EXPERIMENT",
                    "parameters": {
                        "initial_probability": {"value": 0.01, "source": "USER_EXPLICIT"},
                        "attempts": {"value": 100 if "尝试100次" in prompt else None},
                        "learning_increment": {"value": 0, "source": "MODEL_PROPOSED"},
                        "probability_cap": {"value": 1, "source": "MODEL_PROPOSED"},
                    },
                }
            )

    store = ExperimentStore(tmp_path / "test.db")
    try:
        pipeline = UnderstandingPipeline(DraftManager(store), client=Template())
        draft = (await pipeline.handle_message("a", "成功率1%，尝试100次"))["draft"]
        assert draft["status"] == "DRAFT_READY"
        assert [s.id for s in draft["spec"].strategies] == ["fixed"]
        partial = (await pipeline.handle_message("b", "成功率1%"))["draft"]
        assert [q["topic"] for q in partial["pending_questions"]] == ["missing_attempts"]
        assert not store.list_experiments()
    finally:
        store.close()

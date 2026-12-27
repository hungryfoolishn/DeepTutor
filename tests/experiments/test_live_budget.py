"""Transport-only checks, no provider calls or model scoring."""

import io

import httpx
import pytest

from scripts.cognitive_lab.live import SerialClient


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("count", "inputs", "outputs"), [(120, 0, 0), (0, 239999, 0), (0, 0, 59489)]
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

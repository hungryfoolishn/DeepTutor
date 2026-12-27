from concurrent.futures import ThreadPoolExecutor
import subprocess
import sys

import pytest

from deeptutor.experiments.service import ExperimentService
from deeptutor.experiments.store import ExperimentStore, RunStateError
from deeptutor.experiments.worker import cancel, claim, recover, work_once
from tests.experiments.test_golden import make_spec


@pytest.fixture
def queue(tmp_path):
    db = tmp_path / "q.db"
    store = ExperimentStore(db)
    service = ExperimentService(store)
    vid = service.create_experiment(make_spec())["version"]["id"]
    rid = service.create_run(vid, "key", queued=True)["id"]
    yield db, service, store, vid, rid
    store.close()


def test_process_progress(queue):
    db, service, store, vid, rid = queue
    subprocess.run(
        [
            sys.executable,
            "-c",
            "from deeptutor.experiments.worker import *; from deeptutor.experiments.store import ExperimentStore; import sys; assert work_once(ExperimentService(ExperimentStore(sys.argv[1])))",
            str(db),
        ],
        check=True,
        timeout=40,
    )
    events = store._conn.execute(
        "SELECT * FROM experiment_events WHERE run_id=? ORDER BY sequence", (rid,)
    ).fetchall()
    assert events[0]["event_type"] == "QUEUED" and events[-1]["event_type"] == "SUCCEEDED"
    assert any(e["event_type"] == "PROGRESS" for e in events)
    assert all(a["completed_units"] <= b["completed_units"] for a, b in zip(events, events[1:]))
    assert service.create_run(vid, "key", queued=True)["reused"]
    assert not work_once(service)
    assert store.get_result(rid)


def test_competing_claim_and_loss(queue):
    db, service, store, vid, rid = queue
    other = ExperimentStore(db)
    with ThreadPoolExecutor(2) as pool:
        winners = [v for v in pool.map(claim, [store, other]) if v]
    other.close()
    assert len(winners) == 1
    assert recover(store) == 0
    with store._conn:
        store._conn.execute("UPDATE experiment_runs SET heartbeat_at='2000' WHERE id=?", (rid,))
    assert recover(store) == 1
    assert store.get_run(rid)["status"] == "INTERRUPTED"
    from deeptutor.experiments.engine import run_experiment

    with pytest.raises(RunStateError):
        store.complete_run(rid, run_experiment(make_spec()), token=winners[0]["claim_token"])
    assert not store.get_result(rid)


def test_cancellation_and_timeout(queue, monkeypatch):
    db, service, store, vid, rid = queue
    assert cancel(store, rid)["status"] == "CANCELLED"
    assert not work_once(service)
    timed = service.create_run(vid, queued=True)["id"]
    work_once(service, timeout=0)
    assert store.get_run(timed)["status"] == "TIMEOUT"
    active = service.create_run(vid, queued=True)["id"]
    from deeptutor.experiments import worker

    original = worker.run_experiment

    def interrupt(spec, progress):
        def callback(done):
            progress(done)
            assert cancel(store, active)["status"] == "CANCEL_REQUESTED"

        return original(spec, progress=callback)

    monkeypatch.setattr(worker, "run_experiment", interrupt)
    work_once(service)
    assert store.get_run(active)["status"] == "CANCELLED"
    assert all(store.get_result(r) is None for r in (rid, timed, active))


def test_api_guards(queue, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from deeptutor.api.routers import experiments as api

    db, service, store, vid, rid = queue
    monkeypatch.setattr(api, "get_experiment_service", lambda: service)
    monkeypatch.setattr("deeptutor.experiments.store.get_experiment_store", lambda: store)
    app = FastAPI()
    app.include_router(api.router)
    client = TestClient(app)
    for route in ("queue", "runs"):
        assert client.post(f"/experiment-versions/{vid}/{route}", json={}).status_code == 409
    service.skip_prediction(vid, "fixed")
    resp = client.post(f"/experiment-versions/{vid}/queue", json={})
    assert resp.status_code == 202
    assert (
        client.post("/experiment-runs/" + resp.json()["run_id"] + "/cancel").json()["status"]
        == "CANCELLED"
    )
    assert client.get(f"/experiment-runs/{rid}/events").json()["events"][0]["sequence"] == 1
    assert "claim_token" not in client.get(f"/experiment-runs/{rid}").json()
    request = {"session_id": "new", "text": "成功率1%，尝试10次", "expect_revision": 0}
    response = client.post("/experiments/drafts/message", json=request)
    did = response.json()["draft"]["draft_id"]
    assert client.post("/experiments/drafts/message", json=request).status_code == 409
    assert client.get("/experiments/drafts?session_id=new").json()["drafts"][0]["draft_id"] == did
    assert client.get("/experiments/drafts/" + did + "?session_id=wrong").status_code == 404
    request["expect_revision"] = 1
    assert client.post("/experiments/drafts/" + did + "/cancel", json=request).status_code == 200
    assert client.post("/experiments/drafts/" + did + "/confirm", json=request).status_code == 409

"""Synthetic, sequential, single host. One child worker with its own connection."""

import json
from multiprocessing import Pipe, Process
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from deeptutor.experiments.engine import run_experiment
from deeptutor.experiments.isolated import IsolatedScientificBackend
from deeptutor.experiments.service import ExperimentService
from deeptutor.experiments.store import ExperimentStore
from deeptutor.experiments.worker import work_once
from tests.experiments.test_golden import make_spec


def child(db, pipe):
    service = ExperimentService(ExperimentStore(db))
    pipe.send(True)
    while pipe.recv():
        pipe.send(work_once(service))


def main(db):
    parent, remote = Pipe()
    start = time.monotonic()
    proc = Process(target=child, args=(db, remote), daemon=True)
    proc.start()
    assert parent.recv()
    print(json.dumps({"startup": time.monotonic() - start}))
    store = ExperimentStore(db)
    service = ExperimentService(store)
    for n, m in [(100, 1000), (100, 10000), (100, 100000), (500, 100000), (1000, 100000)]:
        spec = make_spec(parameters={"attempts": n, "simulations": m})
        vid = service.create_experiment(spec)["version"]["id"]
        for rep in range(6):
            for mode in ("local", "worker", "isolated"):
                t = time.monotonic()
                admission = None
                events = None
                if mode == "worker":
                    run = service.create_run(vid, queued=True)
                    admission = time.monotonic() - t
                    parent.send(True)
                    assert parent.recv()
                    result = service.get_run_result(run["id"])["result_json"]
                    events = store._conn.execute(
                        "SELECT count(*) FROM experiment_events WHERE run_id=?", (run["id"],)
                    ).fetchone()[0]
                else:
                    execute = (
                        run_experiment if mode == "local" else IsolatedScientificBackend().execute
                    )
                    result = execute(spec).model_dump_json()
                print(
                    json.dumps(
                        dict(
                            attempts=n,
                            simulations=m,
                            repetition=rep,
                            mode=mode,
                            seconds=time.monotonic() - t,
                            bytes=len(result.encode()),
                            events=events,
                            admission=admission,
                        )
                    ),
                    flush=True,
                )
    parent.send(False)
    proc.join()
    store.close()


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        main(Path(d) / "benchmark.db")

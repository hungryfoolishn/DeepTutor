"""Reproduce in a temporary home. Run with PYTHONPATH=. and TMPDIR on local tmpfs."""
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path
from time import monotonic,sleep
from deeptutor.experiments.store import ExperimentStore
from deeptutor.experiments.service import ExperimentService
from deeptutor.experiments.worker import recover,cancel
from tests.experiments.test_golden import make_spec

with TemporaryDirectory() as tmp:
    path=Path(tmp)/"test.db"
    store=ExperimentStore(path)
    service=ExperimentService(store)
    vid=service.create_experiment(make_spec(parameters={"attempts":1000,"simulations":100000}))["version"]["id"]
    for mode in ("cancel","crash"):
        rid=service.create_run(vid,queued=True)["id"]
        child=subprocess.Popen([sys.executable,"-c","from deeptutor.experiments.worker import work_once, ExperimentService;from deeptutor.experiments.store import ExperimentStore;import sys;assert work_once(ExperimentService(ExperimentStore(sys.argv[1])))",str(path)])
        try:
            start=monotonic()
            while store.get_run(rid)["completed_units"]==0:
                assert monotonic()-start<15 and child.poll() is None
                sleep(.005)
            start=monotonic()
            if mode=="cancel":
                assert cancel(store,rid)["status"]=="CANCEL_REQUESTED"
                assert child.wait(timeout=10)==0
            else:
                child.kill()
                child.wait(timeout=10)
                assert recover(store)==0
                with store._conn:
                    store._conn.execute("UPDATE experiment_runs SET heartbeat_at='2000-01-01' WHERE id=?",(rid,))
                assert recover(store)==1
            row=store.get_run(rid)
            assert row["status"]==("CANCELLED" if mode=="cancel" else "INTERRUPTED")
            assert store.get_result(rid) is None
            print(json.dumps(dict(mode=mode,status=row["status"],units=row["completed_units"],elapsed_s=monotonic()-start,result=False,heartbeat_aged=mode=="crash")))
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
    store.close()

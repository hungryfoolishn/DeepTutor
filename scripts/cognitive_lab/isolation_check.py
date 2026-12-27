"""Only synthetic data and fixed, reviewed probes. Linux with bubblewrap."""

import asyncio
import json
from pathlib import Path
import subprocess
import tempfile

from deeptutor.experiments.isolated import _command
from deeptutor.services.sandbox.config import SandboxSettings, build_backend


def main():
    backend = build_backend(SandboxSettings.from_env())
    print(
        json.dumps(
            dict(
                candidate=type(backend).__name__,
                level=backend.level.value,
                health=asyncio.run(backend.health()),
            )
        )
    )
    command = _command()
    prefix = command[: command.index("-m")]
    with tempfile.TemporaryDirectory() as tmp:
        marker = Path(tmp) / "synthetic-input"
        marker.write_text("synthetic")
        program = """
import os,sys,resource,socket,math,json,numpy as np
from pathlib import Path
assert not Path(sys.argv[1]).exists()
assert "SYNTHETIC_TEST_SECRET" not in os.environ
assert not Path("/tmp/marker").exists()
Path("/tmp/marker").write_text("x")
assert not os.access("/app",os.W_OK)
assert not os.access("/deps",os.W_OK)
assert set(os.listdir("/proc/net")) or False
assert all(name=="lo" for _,name in socket.if_nameindex())
assert resource.getrlimit(resource.RLIMIT_CPU)[0]==30
assert resource.getrlimit(resource.RLIMIT_AS)[0]==536870912
assert resource.getrlimit(resource.RLIMIT_FSIZE)[0]==8388608
assert math.sqrt(9)==3
assert np.arange(6).sum()==15
print(json.dumps(dict(python=sys.version.split()[0],numpy=np.__version__,rng=np.random.default_rng(42).random(3).tolist(),interfaces=socket.if_nameindex(),limits="verified",env="clean",tmp="fresh",outside="hidden")))
"""

        def probe():
            result = subprocess.run(
                prefix + ["-c", program, str(marker)],
                capture_output=True,
                env={"SYNTHETIC_TEST_SECRET": "synthetic"},
                timeout=35,
            )
            if result.returncode:
                raise RuntimeError(result.stderr.decode()[:500])
            return json.loads(result.stdout)

        one = probe()
        assert probe() == one
        print(json.dumps(one))
        invalid = subprocess.run(command, input=b"{}", capture_output=True, timeout=35, env={})
        assert invalid.returncode and not invalid.stdout
        try:
            subprocess.run(
                prefix + ["-c", "import time;time.sleep(5)"],
                timeout=0.5,
                env={},
                capture_output=True,
            )
        except subprocess.TimeoutExpired:
            print(
                json.dumps(dict(timeout="terminated", invalid="rejected", recovery=probe() == one))
            )
        else:
            raise AssertionError("timeout not enforced")


if __name__ == "__main__":
    main()

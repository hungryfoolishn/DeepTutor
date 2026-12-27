"""Linux-only, fixed EXP-001 program. No shell, user command or fallback."""

from pathlib import Path
import subprocess
import sysconfig
import threading

from deeptutor.experiments.models import DEFAULT_BUDGET, ExperimentResultEnvelope, ExperimentSpec

_slots = threading.BoundedSemaphore(2)


def _command() -> list[str]:
    base = Path(__file__).resolve().parent
    packages = Path(sysconfig.get_path("purelib"))
    cmd = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
        "--setenv",
        "OPENBLAS_NUM_THREADS",
        "1",
        "--setenv",
        "OMP_NUM_THREADS",
        "1",
        "--setenv",
        "PYTHONPATH",
        "/app:/deps",
    ]
    for module in ("models.py", "engine.py", "scientific_main.py"):
        cmd += ["--ro-bind", str(base / module), "/app/deeptutor/experiments/" + module]
    for package in (
        "pydantic",
        "pydantic_core",
        "typing_inspection",
        "annotated_types",
        "typing_extensions.py",
        "numpy",
        "numpy.libs",
    ):
        cmd += ["--ro-bind", str(packages / package), "/deps/" + package]
    return cmd + [
        "--remount-ro",
        "/",
        "--",
        "/usr/bin/prlimit",
        "--cpu=30",
        "--as=536870912",
        "--fsize=8388608",
        "--nofile=64",
        "--",
        "/usr/bin/python3",
        "-BS",
        "-m",
        "deeptutor.experiments.scientific_main",
    ]


class IsolatedScientificBackend:
    def execute(self, spec: ExperimentSpec, *, timeout: float = 35) -> ExperimentResultEnvelope:
        if not _slots.acquire(blocking=False):
            raise RuntimeError("isolated worker busy")
        try:
            proc = subprocess.run(
                _command(),
                input=spec.model_dump_json().encode(),
                capture_output=True,
                timeout=min(timeout, 35),
                env={},
                check=True,
            )
            if len(proc.stdout) > DEFAULT_BUDGET.max_output_bytes:
                raise ValueError("result exceeds output limit")
            return ExperimentResultEnvelope.model_validate_json(proc.stdout)
        finally:
            _slots.release()

"""Internal fixed entry point inside the isolated mount namespace."""

import sys

from deeptutor.experiments.engine import run_experiment
from deeptutor.experiments.models import DEFAULT_BUDGET, ExperimentSpec

if __name__ == "__main__":
    spec = ExperimentSpec.model_validate_json(sys.stdin.buffer.read(65537))
    result = run_experiment(spec).model_dump_json().encode()
    if len(result) > DEFAULT_BUDGET.max_output_bytes:
        raise ValueError("result exceeds output limit")
    sys.stdout.buffer.write(result)

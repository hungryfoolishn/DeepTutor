"""Run from project root with python -m scripts.cognitive_lab.equivalence OUTPUT."""

import gzip
import json
from pathlib import Path
import sys
import time

from deeptutor.experiments.engine import run_experiment
from deeptutor.experiments.isolated import IsolatedScientificBackend
from deeptutor.experiments.models import ExperimentSpec
from deeptutor.experiments.store import _digest_result


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    cases = (
        [(0.01, 100, n) for n in [1000, 10000, 100000]]
        + [(0.03, 500, 10000), (0.5, 10, 10000), (0, 100, 1000), (1, 100, 1000), (0.01, 0, 1000)]
        + [(0.01, 100, 100000)] * 2
    )
    for i, (p, n, m) in enumerate(cases, 1):
        name = f"EQ{i:02d}"
        strategy = (
            {"id": "fixed"}
            if i < 9
            else {
                "id": "learning",
                "learning_increment": 0.001 if i == 9 else 0,
                "probability_cap": 0.1,
            }
        )
        spec = ExperimentSpec(
            experiment_type="repeated_probability",
            title=name,
            question=name,
            parameters=dict(initial_probability=p, attempts=n, simulations=m, seed=42),
            strategies=[strategy],
        )
        outputs = []
        for level, execute in [("L1", run_experiment), ("L2", IsolatedScientificBackend().execute)]:
            t = time.monotonic()
            result = execute(spec)
            elapsed = time.monotonic() - t
            outputs.append(result)
            raw = result.model_dump_json().encode()
            (out / f"{name}-{level}.json.gz").write_bytes(gzip.compress(raw, mtime=0))
            print(
                json.dumps(
                    dict(
                        case=name,
                        level=level,
                        seconds=elapsed,
                        bytes=len(raw),
                        digest=_digest_result(result),
                        successes=result.strategies[0].success_count,
                    )
                ),
                flush=True,
            )
        assert outputs[0].strategies == outputs[1].strategies and _digest_result(
            outputs[0]
        ) == _digest_result(outputs[1])


if __name__ == "__main__":
    main(Path(sys.argv[1]))

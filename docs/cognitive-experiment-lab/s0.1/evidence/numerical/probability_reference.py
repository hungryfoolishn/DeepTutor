"""Independent numerical reference for EXP-001 (task §9.3).

This is a TEST REFERENCE ONLY. Its output constants must never be hardcoded
into the production system. It uses the stdlib random module and the direct
product formula — deliberately different from the engine's numpy/log-domain
implementation — so agreement between the two is real cross-validation.
"""

from __future__ import annotations

import math
import random


def run(
    p: float = 0.01,
    n: int = 100,
    delta: float = 0.0,
    cap: float = 0.1,
    trials: int = 100000,
    seed: int = 42,
) -> tuple[float, float]:
    """Return (exact, simulated) P(at least one success)."""
    if not (
        0 <= p <= cap <= 1
        and delta >= 0
        and n >= 0
        and trials > 0
    ):
        raise ValueError()

    rates = [min(cap, p + i * delta) for i in range(n)]
    exact = 1 - math.prod(1 - r for r in rates)

    rng = random.Random(seed)
    hits = sum(any(rng.random() < r for r in rates) for _ in range(trials))
    return exact, hits / trials


if __name__ == "__main__":
    exact_a, sim_a = run(p=0.01, n=100, delta=0.0, cap=1.0, trials=100000, seed=42)
    exact_b, sim_b = run(p=0.01, n=100, delta=0.001, cap=0.1, trials=100000, seed=42)
    print(f"fixed   exact={exact_a:.16f} sim={sim_a:.6f}")
    print(f"learned exact={exact_b:.16f} sim={sim_b:.6f}")

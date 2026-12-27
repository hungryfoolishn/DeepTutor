"""Deterministic scientific computing engine for EXP-001 (TRUSTED_ENGINE_EXECUTION).

This module executes ONLY predefined, reviewed numeric implementations.
It never accepts arbitrary Python source, never evals/execs user input,
and never calls an LLM (R3, R14).

Numerical notes:
- Analytical fixed-probability: 1 - (1-p)**n, computed via -expm1(n*log1p(-p))
  so tiny p and huge n stay stable (underflow-safe).
- Analytical learning: 1 - prod(1 - p_i) computed in the log domain with
  log1p(-p_i) summed via math.fsum, then -expm1(total). This keeps the
  reference-semantics product without intermediate underflow.
- Monte Carlo: numpy PCG64 (numpy.random.Generator), batched, with REAL
  cumulative convergence checkpoints (no fabricated curves).
- Statistical acceptance: |estimate - theory| <= max(5*SE, 5/N), recorded
  alongside the result; Wilson 95% CI for near-0/1 robustness.
"""

from __future__ import annotations

import math
import sys

from deeptutor.experiments.models import (
    ENGINE_NAME,
    CurvePoint,
    ExperimentResultEnvelope,
    ExperimentSpec,
    ProbabilityParameters,
    StrategyResult,
    StrategySpec,
)

ENGINE_VERSION = "1.0"
RNG_ALGORITHM = "numpy PCG64 (numpy.random.default_rng)"

_CONVERGENCE_POINTS = 32


def _finite(value: float) -> float:
    result = float(value)
    if math.isnan(result) or math.isinf(result):
        raise ValueError("engine produced a non-finite value")
    return result


# ---------------------------------------------------------------------------
# Analytical engines
# ---------------------------------------------------------------------------


def analytical_fixed(p: float, n: int) -> float:
    """P(at least one success) for n independent attempts at fixed p."""
    if p <= 0.0:
        return 0.0
    if n <= 0:
        return 0.0
    if p >= 1.0:
        return 1.0
    # 1 - (1-p)^n computed stably: -expm1(n * log1p(-p)).
    return _finite(-math.expm1(n * math.log1p(-p)))


def attempt_rates(p0: float, n: int, delta: float, cap: float | None) -> list[float]:
    """Conditional success probability of each attempt under the learning model.

    p_i = min(cap, p0 + (i-1)*delta) for attempt i = 1..n (conditioned on all
    previous attempts having failed). delta=0 or cap<=p0 degenerates to fixed.
    """
    if n <= 0:
        return []
    effective_cap = cap if cap is not None else min(1.0, p0 + (n - 1) * delta)
    if delta <= 0.0 or effective_cap <= p0:
        return [min(1.0, p0)] * n
    return [min(effective_cap, p0 + i * delta) for i in range(n)]


def analytical_learning(p0: float, n: int, delta: float, cap: float | None) -> float:
    """P(at least one success) = 1 - prod(1 - p_i), log-domain stable."""
    if n <= 0:
        return 0.0
    rates = attempt_rates(p0, n, delta, cap)
    if not rates:
        return 0.0
    if rates[0] >= 1.0:
        return 1.0
    # sum of log1p(-p_i) — exact product via expm1, fsum keeps long sums exact.
    log_total = math.fsum(math.log1p(-r) for r in rates if r > 0.0)
    return _finite(-math.expm1(log_total))


def analytical_probability(spec: ExperimentSpec, strategy: StrategySpec) -> float:
    params = spec.parameters
    return analytical_learning(
        params.initial_probability,
        params.attempts,
        strategy.learning_increment,
        strategy.probability_cap,
    )


def probability_curve(spec: ExperimentSpec, strategy: StrategySpec) -> list[CurvePoint]:
    """Cumulative P(at least one success by attempt k) for k = 1..n."""
    params = spec.parameters
    rates = attempt_rates(
        params.initial_probability,
        params.attempts,
        strategy.learning_increment,
        strategy.probability_cap,
    )
    points: list[CurvePoint] = []
    if not rates:
        return points
    running = 0.0
    log_running = 0.0  # incremental sum of log1p(-p_i), O(n) total
    for k, rate in enumerate(rates, start=1):
        if rate >= 1.0:
            running = 1.0
        else:
            log_running += math.log1p(-rate)
            running = -math.expm1(log_running)
        # Downsample for charting: keep ~min(n, 200) points.
        step = max(1, len(rates) // 200)
        if k % step == 0 or k == len(rates) or k == 1:
            points.append(CurvePoint(x=k, y=_finite(running)))
    return points


def condition_success_curve(spec: ExperimentSpec, strategy: StrategySpec) -> list[CurvePoint]:
    """Conditional success probability of each attempt (chart D)."""
    params = spec.parameters
    rates = attempt_rates(
        params.initial_probability,
        params.attempts,
        strategy.learning_increment,
        strategy.probability_cap,
    )
    points: list[CurvePoint] = []
    step = max(1, len(rates) // 200)
    for k, rate in enumerate(rates, start=1):
        if k % step == 0 or k == len(rates) or k == 1:
            points.append(CurvePoint(x=k, y=_finite(rate)))
    return points


# ---------------------------------------------------------------------------
# Monte Carlo engine (real simulation, real convergence checkpoints)
# ---------------------------------------------------------------------------


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson score interval at ~95% (stable near 0 and 1)."""
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = p + z2 / (2.0 * total)
    spread = z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)
    return (max(0.0, (center - spread) / denom), min(1.0, (center + spread) / denom))


def _simulate_strategy(
    params: ProbabilityParameters,
    strategy: StrategySpec,
    progress=None,
) -> tuple[int, list[CurvePoint]]:
    """Run the real Monte Carlo simulation.

    Returns (success_count, convergence_points). Convergence points are the
    genuine cumulative success ratio evaluated exactly at batch boundaries —
    batches are aligned to the checkpoints, so each point is the true
    cumulative estimate up to that simulation count (never fabricated).
    """
    import numpy as np

    n = params.attempts
    total = params.simulations
    rates = np.asarray(
        attempt_rates(
            params.initial_probability,
            n,
            strategy.learning_increment,
            strategy.probability_cap,
        ),
        dtype=np.float64,
    )
    rng = np.random.default_rng(params.seed)

    # Linear-spaced checkpoint counts, deduped, capped at _CONVERGENCE_POINTS.
    checkpoints: set[int] = set()
    for i in range(_CONVERGENCE_POINTS):
        value = int(round(total * (i + 1) / _CONVERGENCE_POINTS))
        if value >= 1:
            checkpoints.add(value)
    checkpoint_list = sorted(checkpoints)

    successes = 0
    done = 0
    convergence: list[CurvePoint] = []
    cp_index = 0
    # Cell budget per batch: rows × attempts × 8 bytes stays ~80MB regardless
    # of attempts (A06 — large-attempt runs must not allocate huge matrices).
    _MAX_CELLS_PER_BATCH = 10_000_000
    max_rows = max(1, _MAX_CELLS_PER_BATCH // max(n, 1))
    while done < total:
        # Batch up to the next checkpoint (or end), bounded by the cell budget.
        target = checkpoint_list[cp_index] if cp_index < len(checkpoint_list) else total
        current = min(target - done, max_rows, 50_000)
        if current <= 0:
            # Checkpoint reached mid-batch; evaluate and advance.
            convergence.append(CurvePoint(x=float(done), y=successes / done))
            cp_index += 1
            continue
        if n == 0:
            batch_success = np.zeros(current, dtype=np.int64)
        elif rates.size == 1 and rates[0] >= 1.0:
            batch_success = np.ones(current, dtype=np.int64)
        else:
            # Uniform draws: shape (current, n) vs rates (n,) — attempt i uses
            # p_i conditioned on all previous failures, so a run succeeds iff
            # some attempt has u_i < p_i.
            draws = rng.random((current, n))
            hits = draws < rates  # (current, n) boolean
            batch_success = hits.any(axis=1).astype(np.int64)
        successes += int(batch_success.sum())
        done += current
        if progress:
            progress(done)
        if done >= target:
            convergence.append(CurvePoint(x=float(done), y=successes / done))
            cp_index += 1
    return successes, convergence


def run_experiment(spec: ExperimentSpec, *, progress=None) -> ExperimentResultEnvelope:
    """Execute the full experiment: analytical + Monte Carlo for each strategy."""
    import numpy as np

    params = spec.parameters
    n = params.attempts
    total = params.simulations
    results: list[StrategyResult] = []

    for strategy in spec.strategies:
        theory = analytical_probability(spec, strategy)
        offset = len(results) * total
        successes, convergence = _simulate_strategy(
            params,
            strategy,
            (lambda done, base=offset: progress(base + done)) if progress else None,
        )
        failures = total - successes
        estimate = successes / total if total else 0.0
        se = math.sqrt(theory * (1.0 - theory) / total) if total > 0 else 0.0
        ci_low, ci_high = wilson_ci(successes, total)
        # Statistical acceptance rule (recorded, not hidden):
        tolerance = max(5.0 * se, 5.0 / total) if total > 0 else 0.0
        passed = abs(estimate - theory) <= tolerance

        payload = {
            "strategy_id": strategy.id,
            "learning_increment": strategy.learning_increment,
            "probability_cap": strategy.probability_cap,
            "initial_probability": params.initial_probability,
            "attempts": n,
            "simulations": total,
            "seed": params.seed,
            "analytical": theory,
            "success_count": successes,
            "rng": RNG_ALGORITHM,
            "engine": ENGINE_NAME,
        }
        import hashlib
        import json

        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()

        results.append(
            StrategyResult(
                strategy_id=strategy.id,
                strategy=strategy,
                analytical_probability=theory,
                simulated_probability=estimate,
                simulations=total,
                success_count=successes,
                failure_count=failures,
                standard_error=se,
                ci95_low=ci_low,
                ci95_high=ci_high,
                seed=params.seed,
                rng_algorithm=RNG_ALGORITHM,
                probability_curve=probability_curve(spec, strategy),
                convergence_curve=convergence,
                condition_success_curve=condition_success_curve(spec, strategy),
                check_passed=passed,
                check_rule=(
                    f"|estimate - theory| <= max(5*SE, 5/N); "
                    f"tolerance={tolerance:.3e}, delta={abs(estimate - theory):.3e}"
                ),
                result_digest=digest,
            )
        )

    return ExperimentResultEnvelope(
        parameters=params,
        strategies=results,
        engine_name=ENGINE_NAME,
        engine_version=ENGINE_VERSION,
        numpy_version=np.__version__,
        python_version=sys.version.split()[0],
    )

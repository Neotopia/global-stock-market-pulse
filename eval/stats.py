"""Small-sample statistics: Wilson score intervals, success rate and stability."""

from __future__ import annotations

import math
from collections import Counter

Z95 = 1.959963984540054


def wilson_interval(successes: int, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion (95 % by default)."""
    if n <= 0:
        return (0.0, 1.0)
    if not 0 <= successes <= n:
        raise ValueError("successes must be between 0 and n")
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def margin_of_error(successes: int, n: int, z: float = Z95) -> float:
    """Half-width of the Wilson interval, in proportion points."""
    lo, hi = wilson_interval(successes, n, z)
    return (hi - lo) / 2


def summarise(outcomes: list[bool]) -> dict:
    """Rate, Wilson interval and margin for a list of pass/fail outcomes."""
    n = len(outcomes)
    k = sum(bool(o) for o in outcomes)
    lo, hi = wilson_interval(k, n)
    return {"n": n, "passed": k, "rate": (k / n) if n else None, "ci95": [lo, hi], "margin": (hi - lo) / 2}


def stability(runs: list[bool]) -> float:
    """Share of runs that agree with the most common outcome (1.0 = fully stable)."""
    if not runs:
        return 0.0
    return Counter(runs).most_common(1)[0][1] / len(runs)

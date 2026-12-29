"""Exact (Clopper-Pearson) 95% intervals. They stay honest for small counts and for 0 of n."""

from collections.abc import Callable
from math import comb

TAIL = 0.025


def interval(successes: int, total: int) -> tuple[float, float] | None:
    if total == 0:
        return None
    low = 0.0 if successes == 0 else _solve(lambda p: 1 - _at_most(successes - 1, total, p), TAIL)
    high = 1.0 if successes == total else 1 - _solve(lambda p: _at_most(successes, total, 1 - p), TAIL)
    return round(low, 4), round(high, 4)


def _at_most(count: int, total: int, p: float) -> float:
    return sum(comb(total, k) * p**k * (1 - p) ** (total - k) for k in range(count + 1))


def _solve(rising: Callable[[float], float], target: float) -> float:
    low, high = 0.0, 1.0
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if rising(middle) < target else (low, middle)
    return low

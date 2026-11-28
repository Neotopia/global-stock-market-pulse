"""Batching and a client-side request cap for Yahoo Finance downloads.

Same behaviour as the F1 feasibility script (validated on 2026-11-28 at
50 tickers per batch and 60 requests per minute), kept separate so the
ingestion package never imports from scripts/.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Sequence


def batches(items: Sequence[str], size: int) -> Iterator[list[str]]:
    """Split items into consecutive batches of at most `size`."""
    if size < 1:
        raise ValueError("batch size must be at least 1")
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


class RateLimiter:
    """Spaces requests so that at most `per_minute` start in any minute."""

    def __init__(
        self,
        per_minute: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if per_minute <= 0:
            raise ValueError("requests per minute must be positive")
        self.interval = 60.0 / per_minute
        self._clock = clock
        self._sleep = sleep
        self._next_allowed: float | None = None
        self.total_wait = 0.0

    def acquire(self) -> None:
        """Block until the next request may start."""
        now = self._clock()
        if self._next_allowed is not None and now < self._next_allowed:
            wait = self._next_allowed - now
            self._sleep(wait)
            self.total_wait += wait
            now = self._next_allowed
        self._next_allowed = now + self.interval

"""Batching and the client-side request cap (no network, fake clock)."""
from __future__ import annotations

import pytest

from ingest.batching import RateLimiter, batches


def test_batches_split_in_order_with_short_last_batch():
    assert list(batches(list("abcde"), 2)) == [["a", "b"], ["c", "d"], ["e"]]
    assert list(batches([], 50)) == []


def test_batch_size_must_be_positive():
    with pytest.raises(ValueError):
        list(batches(["a"], 0))


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_rate_limiter_caps_at_60_per_minute():
    fake = FakeClock()
    limiter = RateLimiter(60, clock=fake.clock, sleep=fake.sleep)
    for _ in range(61):
        limiter.acquire()
    # first request is free, the next 60 are spaced one second apart
    assert fake.now == pytest.approx(60.0)
    assert limiter.total_wait == pytest.approx(60.0)


def test_rate_limiter_does_not_sleep_when_requests_are_slow():
    fake = FakeClock()
    limiter = RateLimiter(60, clock=fake.clock, sleep=fake.sleep)
    limiter.acquire()
    fake.now += 5
    limiter.acquire()
    assert fake.sleeps == []


def test_rate_limiter_rejects_non_positive_cap():
    with pytest.raises(ValueError):
        RateLimiter(0)

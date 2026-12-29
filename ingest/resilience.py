"""What a loader does when its source does not answer.

1. Retry: temporary errors only (timeout, connection, 429, 5xx), with growing waits.
   Yahoo is asked ticker by ticker: OutageGuard tells an outage from one bad ticker.
2. Keep going on the stored data while it is recent enough, with a visible warning.
3. Fail once the stored data is too old, or when there is none.

Any other error (e.g. 400, unreadable file) fails at once: waiting does not fix it.
"""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import date

logger = logging.getLogger(__name__)

# Seconds before each new attempt. The waits of all sources must fit in the job limit
# (timeout-minutes in refresh-data.yml), even if every source is down.
RETRY_WAITS = (30.0, 120.0, 300.0)
GUARD_WAITS = (60.0, 180.0, 300.0)
OUTAGE_STREAK = 10           # tickers in a row without data: the source is down, not the ticker
TEMPORARY_STATUS = {429, 500, 502, 503, 504}


class SourceUnavailable(RuntimeError):
    """The source still gives a temporary error after every attempt."""


def get_with_retry(url: str, *, source: str, timeout: float = 60.0, headers: dict | None = None,
                   waits: tuple[float, ...] = RETRY_WAITS, get: Callable | None = None,
                   sleep: Callable[[float], None] = time.sleep):
    """GET `url`; the caller checks the status of a non-temporary answer (404, 400...)."""
    import requests

    get = get or requests.get
    for attempt in range(len(waits) + 1):
        try:
            resp = get(url, timeout=timeout, headers=headers)
            if resp.status_code not in TEMPORARY_STATUS:
                return resp
            problem = f"HTTP {resp.status_code}"
        except (requests.Timeout, requests.ConnectionError) as exc:
            problem = type(exc).__name__
        logger.warning("%s: attempt %d/%d failed (%s)", source, attempt + 1, len(waits) + 1, problem)
        if attempt < len(waits):
            sleep(waits[attempt])
    raise SourceUnavailable(f"{source} unavailable after {len(waits) + 1} attempts ({problem})")


class OutageGuard:
    """Pauses a ticker-by-ticker load when the source stops answering.

    After OUTAGE_STREAK failures in a row it waits, then lets the load go on. When every
    wait is used and the source still fails, `down` is set and the load must stop.
    """

    def __init__(self, source: str, waits: tuple[float, ...] = GUARD_WAITS,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.source, self.down = source, False
        self._waits, self._sleep, self._streak = list(waits), sleep, 0

    def answered(self) -> None:
        self._streak = 0

    def failed(self) -> None:
        self._streak += 1
        if self._streak < OUTAGE_STREAK:
            return
        self._streak = 0
        if not self._waits:
            self.down = True
            logger.error("%s: still no answer, load stopped", self.source)
            return
        wait = self._waits.pop(0)
        logger.warning("%s: %d failures in a row, waiting %.0f s", self.source, OUTAGE_STREAK, wait)
        self._sleep(wait)


def accept_stored_data(source: str, last_date: date | None, today: date, max_age_days: int,
                       cause: SourceUnavailable) -> None:
    """Warn (GitHub annotation) when the stored data is recent enough, else raise `cause`."""
    if last_date is None or (today - last_date).days > max_age_days:
        logger.error("%s: stored data ends on %s, more than %d days ago", source, last_date, max_age_days)
        raise cause
    print(f"::warning::{source} did not answer: stored data kept, last date {last_date}", flush=True)

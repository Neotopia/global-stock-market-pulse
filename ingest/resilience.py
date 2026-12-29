"""What a loader does when its source does not answer.

1. Retry: temporary errors only (timeout, connection, 429, 5xx), with growing waits.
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

RETRY_WAITS = (10.0, 30.0)                     # seconds before the 2nd and 3rd attempts
TEMPORARY_STATUS = {429, 500, 502, 503, 504}


class SourceUnavailable(RuntimeError):
    """The source still gives a temporary error after every attempt."""


def get_with_retry(url: str, *, source: str, timeout: float = 30.0, headers: dict | None = None,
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


def accept_stored_data(source: str, last_date: date | None, today: date, max_age_days: int,
                       cause: SourceUnavailable) -> None:
    """Warn (GitHub annotation) when the stored data is recent enough, else raise `cause`."""
    if last_date is None or (today - last_date).days > max_age_days:
        logger.error("%s: stored data ends on %s, more than %d days ago", source, last_date, max_age_days)
        raise cause
    print(f"::warning::{source} did not answer: stored data kept, last date {last_date}", flush=True)

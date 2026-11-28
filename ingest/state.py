"""Per-ticker ingestion state for the incremental price load (pure logic).

The cursor is per ticker: each row of `ingestion_state` remembers the last
session loaded, so a ticker added later gets its full history while the
others only re-read their last few sessions.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

LOOKBACK_SESSIONS = 5      # sessions re-read on every run (late corrections)
FULL_HISTORY_YEARS = 5     # history loaded for a new ticker or a full refresh
MAX_FAILURES = 5           # consecutive failures before a ticker is set inactive


@dataclass
class TickerState:
    ticker: str
    last_date: date | None = None
    consecutive_failures: int = 0
    active: bool = True

    def as_row(self, updated_at: date) -> dict:
        return {
            "ticker": self.ticker,
            "last_date": self.last_date,
            "consecutive_failures": self.consecutive_failures,
            "active": self.active,
            "updated_at": updated_at,
        }


def is_trading_day(day: date) -> bool:
    """Weekday check. Exchange holidays are not modelled: on a holiday the
    5-session re-read still returns rows, so the 0-row guard stays quiet."""
    return day.weekday() < 5


def last_session(today: date) -> date:
    """Most recent weekday on or before `today` (the run is after the close)."""
    day = today
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day


def full_history_start(today: date, years: int = FULL_HISTORY_YEARS) -> date:
    return (pd.Timestamp(today) - pd.DateOffset(years=years)).date()


def is_up_to_date(state: TickerState, today: date) -> bool:
    """True when the last session is already loaded: no request is sent."""
    return state.last_date is not None and state.last_date >= last_session(today)


def next_start(state: TickerState, today: date, lookback: int = LOOKBACK_SESSIONS) -> date:
    """First date to request: full history for a new ticker, otherwise the
    last loaded session minus `lookback - 1` sessions (so `lookback` sessions
    are re-read, the last loaded one included)."""
    if state.last_date is None:
        return full_history_start(today)
    return (pd.Timestamp(state.last_date) - pd.offsets.BDay(lookback - 1)).date()


def record_result(state: TickerState, rows: int, max_date: date | None,
                  max_failures: int = MAX_FAILURES) -> TickerState:
    """Update a ticker's state after a download: success resets the failure
    count, an empty or failed download increments it and deactivates the
    ticker once it reaches `max_failures`. History is never deleted."""
    if rows > 0:
        last = max(d for d in (state.last_date, max_date) if d is not None)
        return TickerState(state.ticker, last, 0, True)
    failures = state.consecutive_failures + 1
    return TickerState(state.ticker, state.last_date, failures, failures < max_failures)


def check_rows_loaded(rows_loaded: int, requests_sent: int, today: date) -> None:
    """Fail the run when requests were sent on a trading day but nothing came back."""
    if is_trading_day(today) and requests_sent > 0 and rows_loaded == 0:
        raise RuntimeError(
            f"0 price rows loaded on trading day {today} after {requests_sent} requests"
        )

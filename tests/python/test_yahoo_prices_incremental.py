"""Incremental dlt price load: pure logic with a fake fetcher (yfinance never called)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from ingest import state as st
from ingest.batching import RateLimiter
from ingest.state import TickerState
from ingest.yahoo_prices import (
    RunReport,
    FX_TICKERS,
    build_universe,
    select_universe,
    summarize_universe,
    collect_batch,
    frame_to_rows,
)

WED = date(2026, 11, 25)
SAT = date(2026, 11, 28)


def history(days, close=10.0, dividend_on=None, split_on=None):
    idx = pd.DatetimeIndex(pd.to_datetime(days)).tz_localize("Europe/Paris")
    frame = pd.DataFrame({
        "Open": close, "High": close + 1, "Low": close - 1, "Close": close,
        "Adj Close": close - 0.5, "Volume": 1000, "Dividends": 0.0, "Stock Splits": 0.0,
    }, index=idx)
    if dividend_on:
        frame.loc[frame.index.date == pd.Timestamp(dividend_on).date(), "Dividends"] = 0.3
    if split_on:
        frame.loc[frame.index.date == pd.Timestamp(split_on).date(), "Stock Splits"] = 2.0
    return frame


class Recorder:
    def __init__(self, frames=None, error=None):
        self.calls = []
        self.frames = frames or {}
        self.error = error

    def __call__(self, ticker, start, end):
        self.calls.append((ticker, start, end))
        if self.error:
            raise self.error
        return self.frames.get(ticker, pd.DataFrame())


def no_wait():
    return RateLimiter(1e9, clock=lambda: 0.0, sleep=lambda s: None)


# ── cursor and next start ─────────────────────────────────────────────────────

def test_new_ticker_starts_five_years_back():
    assert st.next_start(TickerState("A"), WED) == date(2021, 11, 25)


def test_known_ticker_rereads_last_five_sessions():
    # last loaded Tue 2026-11-24 -> re-read from Tue 2026-11-18 (5 sessions)
    assert st.next_start(TickerState("A", date(2026, 11, 24)), WED) == date(2026, 11, 18)


def test_last_session_on_weekend_is_friday():
    assert st.last_session(SAT) == date(2026, 11, 27)
    assert st.last_session(WED) == WED


def test_up_to_date_on_weekend_and_on_same_day():
    assert st.is_up_to_date(TickerState("A", date(2026, 11, 27)), SAT)
    assert st.is_up_to_date(TickerState("A", WED), WED)
    assert not st.is_up_to_date(TickerState("A", date(2026, 11, 24)), WED)
    assert not st.is_up_to_date(TickerState("A"), WED)


# ── failure counting ──────────────────────────────────────────────────────────

def test_success_resets_failures_and_moves_cursor_forward_only():
    s = st.record_result(TickerState("A", WED, 3, True), 4, date(2026, 11, 20))
    assert (s.last_date, s.consecutive_failures, s.active) == (WED, 0, True)


def test_inactive_after_five_consecutive_failures():
    s = TickerState("A", WED)
    for expected in range(1, 6):
        s = st.record_result(s, 0, None)
        assert s.consecutive_failures == expected
    assert s.active is False and s.last_date == WED


# ── 0-row guard ───────────────────────────────────────────────────────────────

def test_zero_rows_on_trading_day_fails():
    with pytest.raises(RuntimeError, match="0 price rows"):
        st.check_rows_loaded(0, 10, WED)


def test_zero_rows_allowed_when_nothing_requested_or_weekend():
    st.check_rows_loaded(0, 0, WED)      # everything up to date
    st.check_rows_loaded(0, 10, SAT)     # not a trading day
    st.check_rows_loaded(5, 10, WED)


# ── universe ─────────────────────────────────────────────────────────────────

def test_universe_is_base_then_fx_then_dim_asset_deduplicated():
    assert select_universe(["AAPL", "^GSPC", "AAPL"], ["AIR.PA", "AAPL", "CW8.PA"]) == [
        "AAPL", "^GSPC", *FX_TICKERS, "AIR.PA", "CW8.PA"]


def test_empty_dim_asset_fails_loudly():
    with pytest.raises(RuntimeError, match="no stock or ETF"):
        select_universe(["AAPL", "^GSPC"], [])
    with pytest.raises(RuntimeError, match="no stock or ETF"):
        select_universe(["AAPL"], [None])


class BrokenPipeline:
    def sql_client(self):
        raise ConnectionError("unreachable")


def test_unreachable_dim_asset_fails_loudly():
    with pytest.raises(RuntimeError, match="cannot read the dlt universe"):
        build_universe(["AAPL"], BrokenPipeline())


def test_fx_rates_always_in_universe_and_not_duplicated():
    assert FX_TICKERS == ["EURUSD=X", "EURGBP=X", "EURCHF=X", "EURSEK=X",
                          "EURDKK=X", "EURNOK=X", "EURPLN=X"]
    assert select_universe(["EURUSD=X", "AAPL"], ["AIR.PA"]).count("EURUSD=X") == 1


def test_summary_counts_new_and_known_tickers():
    universe = select_universe(["AAPL"], ["AIR.PA", "MC.PA"])
    states = {"AAPL": st.TickerState("AAPL", WED), "MC.PA": st.TickerState("MC.PA", None, 2)}
    s = summarize_universe(universe, ["AAPL"], ["AIR.PA", "MC.PA"], states)
    assert (s.total, s.base, s.fx, s.assets) == (10, 1, 7, 2)
    assert (s.new, s.known) == (9, 1)


# ── frame to rows ─────────────────────────────────────────────────────────────

def test_frame_to_rows_keeps_raw_and_adjusted_close_and_actions():
    prices, actions = frame_to_rows(
        "A", history(["2026-11-24", "2026-11-25"], dividend_on="2026-11-24", split_on="2026-11-25"))
    assert prices[0] == {"ticker": "A", "date": date(2026, 11, 24), "open": 10.0, "high": 11.0,
                         "low": 9.0, "close": 10.0, "adj_close": 9.5, "volume": 1000}
    assert actions == [
        {"ticker": "A", "date": date(2026, 11, 24), "action_type": "dividend", "value": 0.3},
        {"ticker": "A", "date": date(2026, 11, 25), "action_type": "split", "value": 2.0},
    ]
    assert frame_to_rows("A", pd.DataFrame()) == ([], [])


# ── collect_batch: skips and requests ────────────────────────────────────────

def test_up_to_date_and_inactive_tickers_send_no_request():
    fetch = Recorder()
    states = {"UP": TickerState("UP", WED), "OFF": TickerState("OFF", None, 5, False)}
    report = RunReport()
    _, _, new = collect_batch(["UP", "OFF"], states, WED, fetch, no_wait(), report)
    assert fetch.calls == [] and new == []
    assert report.up_to_date == ["UP"] and report.inactive == ["OFF"]


def test_requests_use_cursor_and_count_failures():
    fetch = Recorder({"OK": history(["2026-11-24", "2026-11-25"])})
    states = {"OK": TickerState("OK", date(2026, 11, 24)), "BAD": TickerState("BAD", WED - pd.Timedelta(days=1), 4)}
    report = RunReport()
    prices, _, new = collect_batch(["OK", "BAD"], states, WED, fetch, no_wait(), report)
    assert fetch.calls[0] == ("OK", date(2026, 11, 18), WED)
    assert len(prices) == 2 and report.rows_loaded == 2 and report.requests_sent == 2
    by = {s.ticker: s for s in new}
    assert by["OK"].last_date == WED and by["OK"].consecutive_failures == 0
    assert by["BAD"].active is False and report.deactivated == ["BAD"]


def test_download_exception_is_a_failure_not_a_crash():
    report = RunReport()
    _, _, new = collect_batch(["X"], {}, WED, Recorder(error=ConnectionError("boom")),
                              no_wait(), report)
    assert report.failed == ["X"] and new[0].consecutive_failures == 1


def test_full_refresh_ignores_state_and_reloads_five_years():
    fetch = Recorder({"OFF": history(["2026-11-25"])})
    states = {"OFF": TickerState("OFF", WED, 5, False)}
    report = RunReport()
    _, _, new = collect_batch(["OFF"], states, WED, fetch, no_wait(), report, full_refresh=True)
    assert fetch.calls == [("OFF", date(2021, 11, 25), WED)]
    assert new[0].active is True and new[0].consecutive_failures == 0

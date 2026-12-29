"""Source outages: retries, tolerated age of the stored data, and the ECB and Yahoo loaders."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest
import requests

from ingest import ecb_estr, ecb_fx, yahoo_fundamentals, yahoo_prices
from ingest.resilience import (GUARD_WAITS, RETRY_WAITS, OutageGuard, SourceUnavailable,
                               accept_stored_data, get_with_retry)

DOWN = SourceUnavailable("down")


def fake_get(*answers):
    """Each answer is a status code or an exception; the last one is repeated."""
    calls = []

    def get(url, timeout, headers):
        answer = answers[min(len(calls), len(answers) - 1)]
        calls.append(url)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(status_code=answer)
    return get, calls


@pytest.mark.parametrize("problem", [503, 429, requests.ReadTimeout(), requests.ConnectionError()])
def test_temporary_error_is_retried(problem):
    get, calls = fake_get(problem, 200)
    waits = []
    assert get_with_retry("u", source="S", get=get, sleep=waits.append).status_code == 200
    assert len(calls) == 2 and waits == [30.0]


def test_gives_up_after_four_attempts():
    get, calls = fake_get(503)
    waits = []
    with pytest.raises(SourceUnavailable, match="HTTP 503"):
        get_with_retry("u", source="S", get=get, sleep=waits.append)
    assert len(calls) == 4 and waits == [30.0, 120.0, 300.0]


@pytest.mark.parametrize("status", [400, 404])
def test_permanent_answer_is_not_retried(status):
    get, calls = fake_get(status)
    assert get_with_retry("u", source="S", get=get, sleep=pytest.fail).status_code == status
    assert len(calls) == 1


def test_stored_data_accepted_up_to_the_limit(capsys):
    accept_stored_data("S", date(2026, 12, 22), date(2026, 12, 29), 7, DOWN)
    assert "::warning::S did not answer" in capsys.readouterr().out
    for last in (date(2026, 12, 21), None):
        with pytest.raises(SourceUnavailable):
            accept_stored_data("S", last, date(2026, 12, 29), 7, DOWN)


def down(*args):
    raise DOWN


def duckdb_pipeline(module, tmp_path):
    dlt = pytest.importorskip("dlt")
    pytest.importorskip("duckdb")
    return module.make_pipeline(dlt.destinations.duckdb(str(tmp_path / "t.duckdb")),
                                pipelines_dir=str(tmp_path / "pipelines"))


def test_estr_outage(tmp_path):
    pipe = duckdb_pipeline(ecb_estr, tmp_path)
    with pytest.raises(SourceUnavailable):
        ecb_estr.run_estr(pipe, down)                                    # nothing stored yet
    csv = f"KEY,TIME_PERIOD,OBS_VALUE\n{ecb_estr.SERIES_KEY},2026-12-24,1.9\n"
    ecb_estr.run_estr(pipe, lambda start: csv)
    assert ecb_estr.run_estr(pipe, down, today=date(2026, 12, 29)) == 0
    with pytest.raises(SourceUnavailable):
        ecb_estr.run_estr(pipe, down, today=date(2027, 1, 5))
    with pytest.raises(SourceUnavailable):
        ecb_estr.run_estr(pipe, down, full=True, today=date(2026, 12, 29))


def test_fx_outage_keeps_the_currencies_already_read(tmp_path):
    pipe = duckdb_pipeline(ecb_fx, tmp_path)

    def csv(cur, day):
        return f"KEY,TIME_PERIOD,OBS_VALUE\n{ecb_fx.series_key(cur)},{day},1.1\n"

    three = ["USD", "GBP", "CHF"]
    ecb_fx.run_fx(pipe, lambda cur, start: csv(cur, "2026-12-24"), currencies=three)
    asked = []

    def down_after_usd(cur, start):
        asked.append(cur)
        return csv(cur, "2026-12-28") if cur == "USD" else down()

    assert ecb_fx.run_fx(pipe, down_after_usd, currencies=three, today=date(2026, 12, 29)) == 1
    assert asked == ["USD", "GBP"]                                       # CHF not asked: ECB is down
    assert ecb_fx.read_last_dates(pipe) == {
        "USD": date(2026, 12, 28), "GBP": date(2026, 12, 24), "CHF": date(2026, 12, 24)}
    with pytest.raises(SourceUnavailable):
        ecb_fx.run_fx(pipe, down_after_usd, currencies=three, today=date(2027, 1, 5))


# ── Yahoo: ticker by ticker ───────────────────────────────────────────────────

def test_guard_waits_longer_each_time_then_gives_up():
    waits = []
    guard = OutageGuard("S", sleep=waits.append)
    for _ in range(9):
        guard.failed()
    guard.answered()                                   # one answer: not an outage
    guard.failed()
    assert waits == []
    for _ in range(9 + 10 + 10):
        guard.failed()
    assert waits == [60.0, 180.0, 300.0] and not guard.down
    for _ in range(10):
        guard.failed()
    assert guard.down


def price_frame(*days):
    idx = pd.DatetimeIndex(pd.to_datetime(list(days))).tz_localize("Europe/Paris")
    return pd.DataFrame({c: 10.0 for c in ("Open", "High", "Low", "Close", "Adj Close")}
                        | {"Volume": 1, "Dividends": 0.0, "Stock Splits": 0.0}, index=idx)


TICKERS = [f"T{i:02d}" for i in range(60)]
TUE, THU = date(2026, 12, 22), date(2026, 12, 24)


def run_prices(pipe, fetch, today, sleeps=None):
    return yahoo_prices.run_prices(
        TICKERS, pipeline=pipe, fetch=fetch, today=today, clock=lambda: 0.0,
        sleep=(sleeps if sleeps is not None else []).append)


def failures(pipe):
    return {t: (s.consecutive_failures, s.active) for t, s in yahoo_prices.read_states(pipe).items()}


def test_prices_outage_keeps_the_stored_prices_and_never_deactivates(tmp_path):
    pipe = duckdb_pipeline(yahoo_prices, tmp_path)
    run_prices(pipe, lambda *a: price_frame("2026-12-22"), TUE)
    for _ in range(6):                                  # five counted failures would deactivate
        report = run_prices(pipe, down, THU)
        assert report.requests_sent == 40               # stopped early, not 60 useless requests
    assert set(failures(pipe).values()) == {(0, True)}
    with pytest.raises(SourceUnavailable):
        run_prices(pipe, down, date(2026, 12, 30))      # stored prices are 8 days old


def test_prices_short_outage_loads_everything_after_the_pause(tmp_path):
    pipe = duckdb_pipeline(yahoo_prices, tmp_path)
    calls, sleeps = [], []

    def fetch(ticker, start, end):
        calls.append(ticker)
        return down() if len(calls) <= 10 else price_frame("2026-12-22")

    report = run_prices(pipe, fetch, TUE, sleeps)
    assert 60.0 in sleeps and 180.0 not in sleeps
    assert report.failed == [] and len(failures(pipe)) == 60


def test_one_dead_ticker_is_asked_twice_and_counted_once(tmp_path):
    pipe = duckdb_pipeline(yahoo_prices, tmp_path)
    calls = []

    def fetch(ticker, start, end):
        calls.append(ticker)
        return pd.DataFrame() if ticker == "T05" else price_frame("2026-12-22")

    report = run_prices(pipe, fetch, TUE)
    assert calls.count("T05") == 2 and report.failed == ["T05"]
    assert failures(pipe)["T05"] == (1, True)


def test_fundamentals_outage(tmp_path):
    pipe = duckdb_pipeline(yahoo_fundamentals, tmp_path)

    def run(fetch, today):
        return yahoo_fundamentals.run_fundamentals(
            TICKERS, pipeline=pipe, fetch=fetch, today=today, clock=lambda: 0.0, sleep=lambda s: None)

    assert run(lambda t: {"marketCap": 1.0}, date(2026, 12, 15)).rows_loaded == 60
    empty = lambda t: {}                                # what yfinance returns on an HTTP 5xx  # noqa: E731
    assert run(empty, date(2026, 12, 22)).requests_sent == 40
    with pytest.raises(SourceUnavailable):
        run(empty, date(2026, 12, 30))
    assert yahoo_fundamentals.read_snapshot_counts(pipe) == {date(2026, 12, 15): 60}


# ── Yahoo: US prices, whose table is replaced at each run ─────────────────────

def us_frame(priced):
    return pd.DataFrame({"Ticker": [f"T{i}" for i in range(10)],
                         "Close": [1.0] * priced + [None] * (10 - priced)})


def test_us_prices_retried_until_complete_and_never_returned_empty():
    answers = [ConnectionError(), us_frame(3), us_frame(9)]
    sleeps = []

    def download(*args):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    tickers = [f"T{i}" for i in range(10)]
    df = yahoo_prices.download_complete_prices(tickers, None, None, download=download, sleep=sleeps.append)
    assert df["Close"].notna().sum() == 9 and sleeps == [60.0, 180.0]
    for bad in (us_frame(7), pd.DataFrame()):
        with pytest.raises(SourceUnavailable, match="stored table kept"):
            yahoo_prices.download_complete_prices(tickers, None, None, download=lambda *a: bad,
                                                  sleep=sleeps.append)


def test_every_source_down_fits_in_the_job_limit():
    import yaml
    from test_refresh_workflow import WORKFLOW

    limit = yaml.safe_load(WORKFLOW.read_text())["jobs"]["refresh"]["timeout-minutes"]
    ecb = 2 * (sum(RETRY_WAITS) + 4 * 60)               # FX and €STR, 60 s without answer each time
    yahoo = 2 * (sum(GUARD_WAITS) + 40 * 10)            # prices and fundamentals, 10 s per ticker
    us = sum(yahoo_prices.US_WAITS)
    rest_of_the_run = 25 * 60                           # dbt builds and tests, 2026-12-29
    assert (ecb + yahoo + us + rest_of_the_run) / 60 < limit

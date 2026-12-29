"""Fundamentals snapshot: pure logic plus an end-to-end run on a local duckdb
destination with a fake Yahoo (no Neon, no network)."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

import load_data
from ingest.batching import RateLimiter
from ingest.yahoo_fundamentals import (
    FundamentalsReport,
    FundamentalsSettings,
    check_snapshot,
    collect_batch,
    detect_dividend_yield_unit,
    fundamentals_due,
    info_to_row,
    last_complete_snapshot,
    normalise_dividend_yield,
    read_snapshot_counts,
)

MON = date(2026, 11, 30)
TS = datetime(2026, 11, 30, 22, 40, tzinfo=timezone.utc)
INFO = {"marketCap": 1e9, "trailingPE": 12.5, "forwardPE": 11.0, "dividendYield": 2.5,
        "profitMargins": 0.1, "debtToEquity": 80.0, "returnOnEquity": 0.15,
        "sector": "Industrials", "country": "France", "currency": "EUR", "quoteType": "EQUITY"}


# ── When a snapshot is due ────────────────────────────────────────────────────

@pytest.mark.parametrize("last, today, expected", [
    (None, date(2026, 12, 1), True),                 # first run
    (date(2026, 12, 1), date(2026, 12, 3), False),   # second run of the week
    (date(2026, 12, 1), date(2026, 12, 7), True),    # last one late (Tuesday), this one on time
    (date(2026, 12, 5), date(2026, 12, 29), True),   # Monday run started on Tuesday (2026-12-29)
])
def test_fundamentals_due_by_age(last, today, expected):
    assert fundamentals_due(last, today) is expected


def test_partial_snapshot_does_not_count():
    full, partial = date(2026, 12, 1), date(2026, 12, 8)
    assert last_complete_snapshot({full: 600, partial: 150}) == full
    assert last_complete_snapshot({full: 600, partial: 590}) == partial
    assert last_complete_snapshot({}) is None


# ── Dividend yield normalisation ──────────────────────────────────────────────

def test_detect_percent_and_fraction():
    assert detect_dividend_yield_unit([2.5, 3.1, 0.8, None, 0]) == "percent"
    assert detect_dividend_yield_unit([0.025, 0.031, 0.008, None]) == "fraction"
    assert detect_dividend_yield_unit([None, 0]) == "fraction"
    # one outlier does not flip a fraction snapshot
    assert detect_dividend_yield_unit([0.02, 0.03, 0.04, 9.0]) == "fraction"


def test_normalise_dividend_yield():
    assert normalise_dividend_yield(2.5, "percent") == pytest.approx(0.025)
    assert normalise_dividend_yield(0.025, "fraction") == 0.025
    assert normalise_dividend_yield(None, "percent") is None
    with pytest.raises(ValueError):
        normalise_dividend_yield(1.0, "basis_points")


# ── Rows ──────────────────────────────────────────────────────────────────────

def test_info_to_row_keeps_raw_values_and_cleans_types():
    info = dict(INFO, forwardPE="Infinity", trailingPE=float("nan"), sector="  ")
    row = info_to_row("AAA.PA", info, MON, TS, "yfinance 1.6.0")
    assert row["ticker"] == "AAA.PA" and row["snapshot_date"] == MON
    assert row["dividend_yield"] == 2.5          # raw: normalised in dbt
    assert row["forward_pe"] is None and row["trailing_pe"] is None and row["sector"] is None
    assert row["market_cap"] == 1e9 and row["quote_type"] == "EQUITY"


def test_info_to_row_none_without_any_wanted_field():
    assert info_to_row("ETF.PA", {"quoteType": "ETF", "longName": "x"}, MON, TS, "v") is None
    assert info_to_row("ETF.PA", None, MON, TS, "v") is None


# ── Batch: skip rule, rate cap, failures ─────────────────────────────────────

class FakeClock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def test_collect_batch_skips_already_snapshotted_and_caps_rate():
    fc = FakeClock()
    limiter = RateLimiter(60, clock=fc.clock, sleep=fc.sleep)
    calls = []

    def fetch(t):
        calls.append(t)
        if t == "BAD":
            raise ConnectionError("boom")
        return {} if t == "ETF" else INFO

    report = FundamentalsReport()
    rows = collect_batch(["AAA", "DONE", "BAD", "ETF", "BBB"], {"DONE"}, MON, fetch,
                         limiter, report, "v", lambda: TS)
    assert calls == ["AAA", "BAD", "ETF", "BBB"]
    assert [r["ticker"] for r in rows] == ["AAA", "BBB"]
    assert report.skipped == ["DONE"] and report.failed == ["BAD"] and report.no_data == ["ETF"]
    assert report.requests_sent == 4 and report.rows_loaded == 2
    assert fc.sleeps == [1.0, 1.0, 1.0]   # 60/min -> one request per second


def test_check_snapshot():
    check_snapshot(FundamentalsReport())                       # nothing to do: fine
    check_snapshot(FundamentalsReport(requests_sent=3, rows_loaded=1))
    with pytest.raises(RuntimeError):
        check_snapshot(FundamentalsReport(requests_sent=3, rows_loaded=0))


# ── End to end on duckdb ──────────────────────────────────────────────────────

def test_run_appends_and_skips_same_day(tmp_path):
    dlt = pytest.importorskip("dlt")
    pytest.importorskip("duckdb")
    from ingest.yahoo_fundamentals import make_pipeline, run_fundamentals

    settings = FundamentalsSettings(batch_size=2, batch_pause=7, pipeline_name="test_fund")
    pipe = make_pipeline(dlt.destinations.duckdb(str(tmp_path / "f.duckdb")), settings,
                         pipelines_dir=str(tmp_path / "p"))
    calls, sleeps = [], []

    def fetch(t):
        calls.append(t)
        return INFO

    kw = dict(pipeline=pipe, fetch=fetch, settings=settings, sleep=sleeps.append,
              clock=lambda: 0.0, now=lambda: TS)
    assert read_snapshot_counts(pipe) == {}
    r1 = run_fundamentals(["A", "B", "C"], today=MON, **kw)
    assert r1.rows_loaded == 3 and 7 in sleeps            # pause between the 2 batches
    r2 = run_fundamentals(["A", "B", "C", "D"], today=MON, **kw)
    assert r2.skipped == ["A", "B", "C"] and r2.rows_loaded == 1
    r3 = run_fundamentals(["A"], today=date(2026, 12, 7), **kw)
    assert r3.rows_loaded == 1
    assert calls == ["A", "B", "C", "D", "A"]
    with pipe.sql_client() as c:
        rows = c.execute_sql(
            f"SELECT ticker, snapshot_date FROM {pipe.dataset_name}.fundamentals_snapshot_raw "
            "ORDER BY snapshot_date, ticker")
    assert len(rows) == 5          # appended, history kept
    assert read_snapshot_counts(pipe) == {MON: 4, date(2026, 12, 7): 1}


# ── CLI ───────────────────────────────────────────────────────────────────────

def test_cli_fundamentals_flags(monkeypatch):
    ran = []
    monkeypatch.setattr(load_data, "run_fundamentals", lambda **kw: ran.append(kw))
    monkeypatch.setattr(load_data, "main", lambda: pytest.fail("main must not run"))

    monkeypatch.setattr(load_data, "make_fundamentals_pipeline", lambda: None)
    monkeypatch.setattr(load_data, "read_snapshot_counts", lambda pipe: {date(2026, 12, 1): 600})

    monkeypatch.setattr(load_data, "_utc_now", lambda: datetime(2026, 12, 3, 3, tzinfo=timezone.utc))
    assert load_data.cli(["--fundamentals-if-due"]) == 0
    assert ran == []                                       # two days old: skipped
    assert load_data.cli(["--fundamentals"]) == 0
    assert len(ran) == 1                                   # explicit: always runs

    monkeypatch.setattr(load_data, "_utc_now", lambda: datetime(2026, 12, 8, 4, tzinfo=timezone.utc))
    assert load_data.cli(["--fundamentals-if-due", "--batch-size", "10"]) == 0
    assert len(ran) == 2 and ran[1]["settings"].batch_size == 10


def test_info_to_row_maps_industry():
    row = info_to_row("AIR.PA", dict(INFO, industry=" Aerospace & Defense "), MON, TS, "v")
    assert row["industry"] == "Aerospace & Defense"
    assert info_to_row("AAA.PA", INFO, MON, TS, "v")["industry"] is None  # absent key -> null column


def test_info_to_row_industry_alone_is_a_wanted_field():
    assert info_to_row("AAA.PA", {"industry": "Banks - Regional"}, MON, TS, "v")["industry"] == "Banks - Regional"

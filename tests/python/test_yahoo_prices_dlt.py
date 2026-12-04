"""End-to-end dlt run against a local duckdb destination, mocked data only
(no Neon, no network)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

dlt = pytest.importorskip("dlt")
duckdb = pytest.importorskip("duckdb")

from ingest.yahoo_prices import PricesSettings, make_pipeline, run_prices  # noqa: E402

MON, TUE, WED = date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25)


def frame(days, close):
    idx = pd.DatetimeIndex(pd.to_datetime(days)).tz_localize("America/New_York")
    out = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close,
                        "Adj Close": close, "Volume": 100, "Dividends": 0.0,
                        "Stock Splits": 0.0}, index=idx)
    return out


class FakeYahoo:
    def __init__(self):
        self.calls = []
        self.starts = {}
        self.data = {}

    def __call__(self, ticker, start, end):
        self.calls.append(ticker)
        self.starts[ticker] = start
        f = self.data.get(ticker, pd.DataFrame())
        return f[(f.index.date >= start) & (f.index.date <= end)] if not f.empty else f


@pytest.fixture
def pipeline(tmp_path):
    db = str(tmp_path / "prices.duckdb")
    return make_pipeline(dlt.destinations.duckdb(db), PricesSettings(pipeline_name="test_prices"),
                         pipelines_dir=str(tmp_path / "pipelines"))


def query(pipeline, sql):
    with pipeline.sql_client() as c:
        return c.execute_sql(sql.format(ds=pipeline.dataset_name))


def run(pipeline, fake, today, tickers=("AAA", "BBB"), **kw):
    return run_prices(list(tickers), pipeline=pipeline, fetch=fake, today=today,
                      settings=PricesSettings(batch_size=1, batch_pause=0,
                                              pipeline_name="test_prices"),
                      sleep=lambda s: None, **kw)


def test_incremental_merge_skip_and_state(pipeline):
    fake = FakeYahoo()
    fake.data["AAA"] = frame(["2026-11-23", "2026-11-24"], 10.0)
    fake.data["AAA"].loc[fake.data["AAA"].index[0], "Dividends"] = 0.5
    fake.data["BBB"] = frame(["2026-11-23", "2026-11-24"], 20.0)

    first = run(pipeline, fake, TUE)
    assert first.rows_loaded == 4 and first.requests_sent == 2

    # same day again: both up to date, no request, no failure
    fake.calls.clear()
    again = run(pipeline, fake, TUE)
    assert fake.calls == [] and again.requests_sent == 0

    # next day: Tuesday corrected, Wednesday new; merge keeps one row per (ticker, date)
    fake.data["AAA"] = frame(["2026-11-23", "2026-11-24", "2026-11-25"], 11.0)
    fake.data["BBB"] = pd.DataFrame()
    run(pipeline, fake, WED)

    rows = query(pipeline, "SELECT ticker, date, close FROM {ds}.prices_daily_raw "
                           "ORDER BY ticker, date")
    assert [(r[0], pd.Timestamp(r[1]).date(), r[2]) for r in rows] == [
        ("AAA", MON, 11.0), ("AAA", TUE, 11.0), ("AAA", WED, 11.0),
        ("BBB", MON, 20.0), ("BBB", TUE, 20.0),   # history kept despite the empty download
    ]
    state = {r[0]: r[1:] for r in query(
        pipeline, "SELECT ticker, last_date, consecutive_failures, active "
                  "FROM {ds}.ingestion_state")}
    assert pd.Timestamp(state["AAA"][0]).date() == WED and state["AAA"][1:] == (0, True)
    assert pd.Timestamp(state["BBB"][0]).date() == TUE and state["BBB"][1:] == (1, True)
    actions = query(pipeline, "SELECT ticker, action_type, value FROM {ds}.corporate_actions_raw")
    assert actions == [("AAA", "dividend", 0.5)]


def test_zero_rows_on_trading_day_fails_the_run(pipeline):
    with pytest.raises(RuntimeError, match="0 price rows"):
        run(pipeline, FakeYahoo(), WED)
    # failures were still recorded before the guard fired
    rows = query(pipeline, "SELECT consecutive_failures FROM {ds}.ingestion_state")
    assert sorted(r[0] for r in rows) == [1, 1]


def test_full_refresh_one_ticker(pipeline):
    fake = FakeYahoo()
    fake.data["AAA"] = frame(["2026-11-24", "2026-11-25"], 10.0)
    run(pipeline, fake, WED, tickers=(), full_refresh_ticker="AAA")
    assert fake.calls == ["AAA"]
    assert query(pipeline, "SELECT count(*) FROM {ds}.prices_daily_raw")[0][0] == 2


def test_unpooled_url_drops_neon_pooler_suffix():
    from ingest.yahoo_prices import unpooled_url

    assert (unpooled_url("postgresql://u:p@ep-x-pooler.c-5.eu-central-1.aws.neon.tech/db?sslmode=require")
            == "postgresql://u:p@ep-x.c-5.eu-central-1.aws.neon.tech/db?sslmode=require")
    assert unpooled_url("postgresql://u:p@localhost:5432/db") == "postgresql://u:p@localhost:5432/db"


def test_outage_that_deactivated_every_ticker_turns_the_run_red(pipeline):
    # Five failed runs in a row (a Yahoo outage) set every ticker inactive.
    # The sixth run then sends no request: it must not pass as a quiet green run.
    for _ in range(5):
        with pytest.raises(RuntimeError, match="0 price rows"):
            run(pipeline, FakeYahoo(), WED)
    with pytest.raises(RuntimeError, match="every ticker .* inactive"):
        run(pipeline, FakeYahoo(), WED)


def test_ticker_added_to_universe_gets_five_years_others_stay_incremental(pipeline):
    fake = FakeYahoo()
    fake.data["AAA"] = frame(["2026-11-23", "2026-11-24"], 10.0)
    run(pipeline, fake, TUE, tickers=("AAA",))

    # dim_asset gains CCC: no ingestion_state row yet, so it starts 5 years back
    fake.data["AAA"] = frame(["2026-11-23", "2026-11-24", "2026-11-25"], 10.0)
    fake.data["CCC"] = frame(["2021-11-26", "2026-11-25"], 5.0)
    fake.calls.clear()
    run(pipeline, fake, WED, tickers=("AAA", "CCC"))
    assert fake.calls == ["AAA", "CCC"]
    assert fake.starts["CCC"] == date(2021, 11, 25)
    assert fake.starts["AAA"] > date(2026, 11, 1)   # incremental re-read only
    state = {r[0]: pd.Timestamp(r[1]).date() for r in query(
        pipeline, "SELECT ticker, last_date FROM {ds}.ingestion_state")}
    assert state == {"AAA": WED, "CCC": WED}
    assert query(pipeline, "SELECT count(*) FROM {ds}.prices_daily_raw "
                           "WHERE ticker = 'CCC'")[0][0] == 2

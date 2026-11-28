"""€STR loader: parsing, incremental window and a duckdb merge (no network)."""
from __future__ import annotations

from datetime import date

import pytest

from ingest.ecb_estr import FIRST_PUBLICATION, SERIES_KEY, build_url, parse_csv, start_date

HEADER = "KEY,FREQ,BENCHMARK_ITEM,DATA_TYPE_EST,TIME_PERIOD,OBS_VALUE\n"


def body(*obs, key=SERIES_KEY):
    return HEADER + "".join(f"{key},B,EU000A2X2A25,WT,{d},{v}\n" for d, v in obs)


def test_parse_csv_keeps_series_rows_sorted_and_typed():
    text = body(("2026-11-03", "2.445"), ("2026-11-02", "2.441")) + body(
        ("2026-11-02", "9.9"), key="EST.B.OTHER.WT").split("\n", 1)[1]
    assert parse_csv(text) == [
        {"date": date(2026, 11, 2), "rate_pct": 2.441, "series_key": SERIES_KEY},
        {"date": date(2026, 11, 3), "rate_pct": 2.445, "series_key": SERIES_KEY},
    ]


def test_parse_csv_skips_blank_values_and_handles_empty_body():
    assert parse_csv(body(("2026-11-02", ""))) == []
    assert parse_csv("") == []


def test_negative_rates_are_kept():
    assert parse_csv(body(("2021-06-01", "-0.564")))[0]["rate_pct"] == -0.564


def test_start_date_full_then_incremental_with_lookback():
    assert start_date(None) == FIRST_PUBLICATION
    assert start_date(date(2026, 11, 27)) == date(2026, 11, 20)
    assert start_date(date(2019, 10, 2)) == FIRST_PUBLICATION


def test_url_targets_the_documented_series():
    url = build_url(date(2026, 11, 1))
    assert url.startswith("https://data-api.ecb.europa.eu/service/data/EST/B.EU000A2X2A25.WT?")
    assert "format=csvdata" in url and "startPeriod=2026-11-01" in url


def test_run_estr_merges_on_date(tmp_path):
    dlt = pytest.importorskip("dlt")
    pytest.importorskip("duckdb")
    from ingest.ecb_estr import make_pipeline, run_estr

    pipe = make_pipeline(dlt.destinations.duckdb(str(tmp_path / "estr.duckdb")),
                         pipelines_dir=str(tmp_path / "pipelines"))
    starts = []

    def fake(data):
        def fetch(start):
            starts.append(start)
            return data
        return fetch

    assert run_estr(pipe, fake(body(("2026-11-02", "2.441"), ("2026-11-03", "2.445")))) == 2
    # second run: incremental window, a revised value and a new day
    assert run_estr(pipe, fake(body(("2026-11-03", "2.450"), ("2026-11-04", "2.442")))) == 2
    assert starts == [FIRST_PUBLICATION, date(2026, 10, 27)]
    with pipe.sql_client() as c:
        rows = c.execute_sql("SELECT date, rate_pct FROM pea_raw.estr_daily_raw ORDER BY date")
    assert [(str(r[0])[:10], r[1]) for r in rows] == [
        ("2026-11-02", 2.441), ("2026-11-03", 2.450), ("2026-11-04", 2.442)]

"""ECB FX loader: parsing, incremental window per currency and a duckdb merge (no network)."""
from __future__ import annotations

from datetime import date

import pytest

from ingest.ecb_fx import CURRENCIES, HISTORY_START, build_url, parse_csv, series_key, start_date

HEADER = "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"


def body(cur, *obs):
    return HEADER + "".join(f"{series_key(cur)},D,{cur},EUR,SP00,A,{d},{v}\n" for d, v in obs)


def test_parse_csv_keeps_the_currency_rows_sorted_and_typed():
    text = body("GBP", ("2022-10-11", "0.8785"), ("2022-10-10", "0.8775")) + body(
        "USD", ("2022-10-10", "0.9707")).split("\n", 1)[1]
    assert parse_csv(text, "GBP") == [
        {"date": date(2022, 10, 10), "currency": "GBP", "rate": 0.8775, "series_key": "EXR.D.GBP.EUR.SP00.A"},
        {"date": date(2022, 10, 11), "currency": "GBP", "rate": 0.8785, "series_key": "EXR.D.GBP.EUR.SP00.A"},
    ]


def test_parse_csv_skips_blank_and_non_positive_values_and_empty_body():
    assert parse_csv(body("HUF", ("2026-11-02", ""), ("2026-11-03", "0")), "HUF") == []
    assert parse_csv("", "USD") == []


def test_start_date_history_then_incremental_with_lookback():
    assert start_date(None) == HISTORY_START
    assert start_date(date(2026, 11, 27)) == date(2026, 11, 20)
    assert start_date(HISTORY_START) == HISTORY_START


def test_url_targets_the_daily_reference_rate():
    url = build_url(["CHF", "USD"], date(2026, 11, 1))
    assert url.startswith("https://data-api.ecb.europa.eu/service/data/EXR/D.CHF+USD.EUR.SP00.A?")
    assert "format=csvdata" in url and "startPeriod=2026-11-01" in url


def test_currency_list_covers_the_universe_without_eur():
    assert "EUR" not in CURRENCIES and len(set(CURRENCIES)) == len(CURRENCIES)
    assert {"USD", "GBP", "CHF", "SEK", "DKK", "NOK", "PLN", "CZK", "HUF",
            "RON", "ISK", "ZAR", "ILS"} <= set(CURRENCIES)


def test_run_fx_merges_on_date_and_currency(tmp_path):
    dlt = pytest.importorskip("dlt")
    pytest.importorskip("duckdb")
    from ingest.ecb_fx import make_pipeline, run_fx

    pipe = make_pipeline(dlt.destinations.duckdb(str(tmp_path / "fx.duckdb")),
                         pipelines_dir=str(tmp_path / "pipelines"))
    calls = []

    def fake(data):
        def fetch(currencies, start):
            calls.append((currencies, start))
            return HEADER + "".join(body(c, *obs)[len(HEADER):] for c, obs in data.items())
        return fetch

    first = {"USD": [("2026-11-02", "1.16")], "GBP": [("2026-11-02", "0.88")]}
    assert run_fx(pipe, fake(first), currencies=["USD", "GBP"]) == 2
    # second run: one request from the oldest last date, a corrected value and a new day
    second = {"USD": [("2026-11-02", "1.17"), ("2026-11-03", "1.15")]}
    assert run_fx(pipe, fake(second), currencies=["USD", "GBP"]) == 2
    assert calls == [(["USD", "GBP"], HISTORY_START), (["USD", "GBP"], date(2026, 10, 26))]
    with pipe.sql_client() as c:
        rows = c.execute_sql(
            "SELECT currency, date, rate FROM pea_raw.ecb_fx_daily_raw ORDER BY currency, date")
    assert [(r[0], str(r[1])[:10], r[2]) for r in rows] == [
        ("GBP", "2026-11-02", 0.88), ("USD", "2026-11-02", 1.17), ("USD", "2026-11-03", 1.15)]
    run_fx(pipe, fake({}), currencies=["USD", "GBP"])
    assert calls[-1][1] == date(2026, 10, 26)          # GBP is late: the window starts from it
    run_fx(pipe, fake({}), currencies=["USD", "CHF"])
    assert calls[-1][1] == HISTORY_START               # new currency: full history

"""STOXX 600 composition: parsing, validation and versioned loading.

Fictional fixture only (never real holdings); loads go to a local duckdb file."""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from ingest import stoxx600 as s

FIXTURE = Path(__file__).parent / "fixtures" / "stoxx600_fictional.csv"
SMALL = {"min_rows": 1, "max_rows": 10}  # the fixture has 6 equity rows, not 600


@pytest.fixture
def parsed():
    return s.parse_holdings(FIXTURE)


# ── Parsing ──────────────────────────────────────────────────────────────────

def test_parse_fixture(parsed):
    as_of, df = parsed
    assert as_of == date(2026, 11, 26)
    assert len(df) == 6  # cash and futures rows dropped
    assert list(df.columns) == list(s.COLUMN_ALIASES)
    first = df.iloc[0]
    assert (first["ticker"], first["exchange"], first["sector"], first["country"]) == (
        "AAA", "Nyse Euronext - Euronext Paris", "Financials", "France")
    assert pd.isna(first["isin"])  # the iShares export has no ISIN column
    assert first.weight_pct == 25.5 and first.market_value == 2_550_000.0


def test_split_lines_merged_and_blank_zero_rows_dropped(tmp_path):
    lines = FIXTURE.read_text().splitlines()
    split = lines[4].replace('"2,000,000.00","20.00"', '"500,000.00","5.00"')
    lines[4] = lines[4].replace('"2,000,000.00","20.00"', '"1,500,000.00","15.00"')
    blank = lines[5].replace('"CCC"', '""').replace('"18.25"', '"0.00"')
    p = tmp_path / "split.csv"
    p.write_text("\n".join(lines + [split, blank]) + "\n")
    _, df = s.parse_holdings(p)
    assert len(df) == 6
    bbb = df[df["ticker"] == "BBB"].iloc[0]
    assert bbb.weight_pct == 20.0 and bbb.market_value == 2_000_000.0
    msgs = [i.message for i in s.validate(df, **SMALL)]
    assert any("1 split line" in m for m in msgs) and any("zero-weight" in m for m in msgs)
    assert _blocking(df) == []


def test_utf8_bom(tmp_path):
    p = tmp_path / "bom.csv"
    p.write_bytes(b"\xef\xbb\xbf" + FIXTURE.read_bytes())
    assert s.parse_holdings(p)[0] == date(2026, 11, 26)


def test_semicolon_german_layout(tmp_path):
    p = tmp_path / "de.csv"
    p.write_text(
        "iShares STOXX Europe 600 UCITS ETF (DE)\n"
        'Positionen per;"27.Nov.2026"\n\n'
        "Emittententicker;Name;Sektor;Anlageklasse;Marktwert;Gewichtung (%);Standort;Börse;ISIN\n"
        '"AAA";"ALPHA";"Financials";"Aktien";"1.234,50";"100,00";"Frankreich";"Xetra";'
        '"FR00000AAA13"\n',
        encoding="utf-8")
    as_of, df = s.parse_holdings(p)
    assert as_of == date(2026, 11, 27)
    assert df.iloc[0].market_value == 1234.5 and df.iloc[0].weight_pct == 100.0


def test_xlsx(tmp_path):
    rows = [r.split(",") for r in [
        "Fund Holdings as of,2026-11-27", "",
        "Ticker,Name,Sector,Asset Class,Weight (%),Location,Exchange,ISIN",
        "AAA,ALPHA,Financials,Equity,100,France,Xetra,FR00000AAA13"]]
    p = tmp_path / "h.xlsx"
    pd.DataFrame(rows).to_excel(p, header=False, index=False)
    as_of, df = s.parse_holdings(p)
    assert as_of == date(2026, 11, 27) and df.iloc[0]["isin"] == "FR00000AAA13"


def test_xml_disguised_as_xls_is_rejected(tmp_path):
    p = tmp_path / "h.xls"
    p.write_text('<?xml version="1.0"?><Workbook/>')
    with pytest.raises(s.CompositionError, match="save as .csv"):
        s.read_rows(p)


def test_missing_columns(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text('Fund Holdings as of,"Nov 27, 2026"\nTicker,Asset Class\nAAA,Equity\n')
    with pytest.raises(s.CompositionError, match="missing columns"):
        s.parse_holdings(p)


def test_missing_as_of(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text(FIXTURE.read_text().replace("Fund Holdings as of", "Something else"))
    with pytest.raises(s.CompositionError, match="preamble"):
        s.parse_holdings(p)


@pytest.mark.parametrize("text,expected", [
    ("26/Nov/2026", date(2026, 11, 26)), ("Nov 27, 2026", date(2026, 11, 27)), ("27.Nov.2026", date(2026, 11, 27)),
    ("27.Dez.2026", date(2026, 12, 27)), ("27/11/2026", date(2026, 11, 27)),
    ("2026-11-27", date(2026, 11, 27)),
])
def test_parse_date(text, expected):
    assert s.parse_date(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("1,234.56", 1234.56), ("1.234,56", 1234.56), ("2,31", 2.31), ("2.31", 2.31),
    ("-", None), ("", None), ("1,000,000", 1_000_000.0),
])
def test_parse_number(text, expected):
    assert s.parse_number(text) == expected


def test_newest_file(tmp_path):
    import os
    old, new = tmp_path / "a.csv", tmp_path / "b.csv"
    old.write_text("x"), new.write_text("x")
    os.utime(old, (1, 1))
    (tmp_path / "notes.txt").write_text("x")
    assert s.newest_file(tmp_path) == new
    with pytest.raises(FileNotFoundError):
        s.newest_file(tmp_path / "empty")


# ── Validation ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("isin,ok", [
    ("US0378331005", True), ("FR00000AAA13", True), ("FR00000AAA14", False),
    ("fr00000aaa13", False), ("FR00000AAA1", False), ("-", False),
])
def test_isin_checksum(isin, ok):
    assert s.isin_checksum_ok(isin) is ok


def test_fixture_is_clean(parsed):
    assert s.validate(parsed[1], **SMALL) == []


def test_default_row_bounds_block_small_file(parsed):
    issues = s.validate(parsed[1])
    assert [i.blocking for i in issues] == [True] and "6 equity rows" in issues[0].message


def _blocking(df):
    return [i.message for i in s.validate(df, **SMALL) if i.blocking]


def test_same_ticker_on_two_exchanges_is_fine_but_duplicate_key_blocks(parsed):
    df = parsed[1].copy()
    assert _blocking(df) == []  # AAA on Paris and on Oslo
    df.loc[5, "exchange"] = df.loc[0, "exchange"]
    assert any("duplicate (ticker, exchange)" in m for m in _blocking(df))


def test_isin_checked_only_when_present(parsed):
    df = parsed[1].copy()
    df.loc[0, "isin"] = "FR00000AAA13"
    assert _blocking(df) == []
    df.loc[0, "isin"] = "FR00000AAA14"
    assert any("invalid ISIN" in m for m in _blocking(df))


def test_weights(parsed):
    df = parsed[1].copy()
    df.loc[0, "weight_pct"] = 20.0  # total 94.3
    assert any("weights sum" in m for m in _blocking(df))
    df.loc[0, "weight_pct"] = 27.0  # total 101.3
    assert any("weights sum" in m for m in _blocking(df))
    df.loc[0, "weight_pct"] = 26.6  # total 100.9: futures/FX can push equities above 100
    assert _blocking(df) == []
    df.loc[0, "weight_pct"] = None
    assert any("without a weight" in m for m in _blocking(df))


def test_unknown_sector_warns_and_empty_location_exchange_block(parsed):
    df = parsed[1].copy()
    df.loc[0, "sector"] = "Space Mining"
    df.loc[1, "country"] = " "
    df.loc[2, "exchange"] = "-"
    issues = s.validate(df, **SMALL)
    assert any(not i.blocking and "Space Mining" in i.message for i in issues)
    assert any(i.blocking and "empty Location" in i.message for i in issues)
    assert any(i.blocking and "empty Exchange" in i.message for i in issues)


def test_check_raises_on_blocking(parsed):
    with pytest.raises(s.CompositionError, match="equity rows"):
        s.check(parsed[1])


# ── Loading (local duckdb, never Neon) ───────────────────────────────────────

dlt = pytest.importorskip("dlt")
duckdb = pytest.importorskip("duckdb")


@pytest.fixture
def pipeline(tmp_path):
    return s.make_pipeline(dlt.destinations.duckdb(str(tmp_path / "s.duckdb")),
                           pipelines_dir=str(tmp_path / "p"), pipeline_name="test_stoxx600")


def _rows(pipeline):
    with pipeline.sql_client() as c:
        return c.execute_sql(
            f"select as_of_date, ticker, exchange, isin from {s.TABLE} "
            "order by as_of_date, ticker, exchange")


def test_versions_kept_and_reload_idempotent(pipeline, tmp_path):
    s.run(FIXTURE, pipeline=pipeline, **SMALL)
    s.run(FIXTURE, pipeline=pipeline, **SMALL)  # same version twice
    assert len(_rows(pipeline)) == 6

    q2 = tmp_path / "q2.csv"
    q2.write_text(FIXTURE.read_text().replace("26/Nov/2026", "26/Feb/2027"))
    s.run(q2, pipeline=pipeline, **SMALL)
    rows = _rows(pipeline)
    assert len(rows) == 12
    assert {str(r[0]) for r in rows} == {"2026-11-26", "2027-02-26"}
    assert all(r[3] is None for r in rows)


def test_blocking_file_loads_nothing(pipeline):
    with pytest.raises(s.CompositionError):
        s.run(FIXTURE, pipeline=pipeline)  # default 550–650 bounds
    with pytest.raises(Exception):
        _rows(pipeline)


def test_cli_dry_run(capsys):
    assert s.main([str(FIXTURE), "--dry-run"]) == 1  # 6 rows: blocked by the bounds
    bad = s.main([str(FIXTURE.with_name("missing.csv")), "--dry-run"])
    assert bad == 1

"""Regression test of the US marts against the L0e baseline.

Unit tests of the pure logic run everywhere. The Neon test is skipped when
DATABASE_URL is absent (CI); the lead runs it locally after each wave.
Failure messages name tables and fields, never row values.
"""

from __future__ import annotations

import datetime as dt
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "baseline"))

import us_marts_baseline as b  # noqa: E402

CUTOFF = dt.date(2026, 10, 31)
START = dt.date(2026, 8, 2)


# ── Pure logic ────────────────────────────────────────────────────────────────


def test_combine_hashes_is_order_independent():
    rows = ["(a,1)", "(b,2)", "(c,3)"]
    assert b.combine_hashes(rows) == b.combine_hashes(list(reversed(rows)))


def test_combine_hashes_detects_changes_and_duplicates():
    base = b.combine_hashes(["(a,1)", "(b,2)"])
    assert b.combine_hashes(["(a,1)", "(b,3)"]) != base
    assert b.combine_hashes(["(a,1)", "(b,2)", "(b,2)"]) != base
    assert b.combine_hashes([]) == "0"


def test_where_daily_cutoff():
    where = b.build_where({"mode": "cutoff", "date_column": "date"}, CUTOFF, START)
    assert where == "WHERE \"date\"::date BETWEEN DATE '2026-08-02' AND DATE '2026-10-31'"


def test_window_start_is_inside_retention():
    assert b.window_start(CUTOFF) == START
    assert b.WINDOW_DAYS < 365


def test_where_rejects_inverted_window():
    with pytest.raises(ValueError):
        b.build_where({"mode": "cutoff", "date_column": "date"}, START, CUTOFF)


def test_where_monthly_excludes_cutoff_month():
    spec = {"mode": "cutoff", "date_column": "month", "monthly": True}
    where = b.build_where(spec, CUTOFF, START)
    assert ">= DATE_TRUNC('month', DATE '2026-08-02')" in where
    assert "< DATE_TRUNC('month', DATE '2026-10-31')" in where


def test_where_empty_outside_cutoff_mode():
    assert b.build_where({"mode": "full"}, CUTOFF, START) == ""
    assert b.build_where({"mode": "count"}, CUTOFF, START) == ""


def test_checksum_sql_quotes_columns_and_table():
    sql = b.build_checksum_sql("daily_returns", ["date", "ticker"], "WHERE x")
    assert 'SELECT "date", "ticker" FROM "public"."daily_returns" WHERE x' in sql
    assert "MD5(t::text)" in sql


def test_identifiers_are_validated():
    with pytest.raises(ValueError):
        b.build_checksum_sql("t; DROP TABLE x", ["a"])
    with pytest.raises(ValueError):
        b.build_checksum_sql("t", ['a"b'])
    with pytest.raises(ValueError):
        b.build_checksum_sql("t", [])


def test_missing_sql_uses_except_all():
    sql = b.build_missing_sql("whale_signals", "whale_signals_history", ["ticker"])
    assert "EXCEPT ALL" in sql and '"whale_signals_history"' in sql


def test_every_mart_of_the_spec_is_covered():
    assert set(b.MART_SPECS) == {
        "daily_returns", "index_performance", "index_monthly_close", "top_movers",
        "sector_top_movers", "whale_signals", "whale_signals_history", "backtest_summary",
    }
    for spec in b.MART_SPECS.values():
        assert spec["mode"] in ("cutoff", "full", "count", "subset")
        if spec["mode"] in ("count", "subset"):
            assert spec.get("reason"), "date-dependent marts must say why"


def _baseline():
    return {
        "cutoff": "2026-10-31",
        "window_start": "2026-08-02",
        "sources": {"raw": {"mode": "full", "row_count": 10, "checksum": "1"}},
        "marts": {
            "a": {"mode": "cutoff", "row_count": 5, "checksum": "42"},
            "c": {"mode": "count", "row_count": 3},
            "s": {"mode": "subset", "reference": "a", "missing_from_reference": 0},
        },
    }


def test_compare_identical_is_clean():
    assert b.compare(_baseline(), _baseline()) == {"sources": [], "marts": []}


def test_compare_reports_checksum_count_and_subset_without_values():
    actual = _baseline()
    actual["marts"]["a"]["checksum"] = "43"
    actual["marts"]["c"]["row_count"] = 4
    actual["marts"]["s"]["missing_from_reference"] = 2
    diff = b.compare(_baseline(), actual)
    assert diff["sources"] == []
    assert diff["marts"] == [
        "a: checksum differs",
        "c: row count 3 -> 4",
        "s: 2 rows missing from a",
    ]
    assert not any("42" in m or "43" in m for m in diff["marts"])


def test_compare_ignores_checksum_in_count_mode_and_flags_missing():
    actual = _baseline()
    actual["marts"]["c"]["checksum"] = "anything"
    del actual["marts"]["a"]
    actual["sources"]["raw"]["checksum"] = "2"
    diff = b.compare(_baseline(), actual)
    assert diff["marts"] == ["a: missing"]
    assert diff["sources"] == ["raw: checksum differs"]


def test_baseline_file_matches_spec():
    data = b.load_baseline()
    assert set(data["marts"]) == set(b.MART_SPECS)
    assert set(data["sources"]) == set(b.SOURCE_SPECS)
    for name, entry in data["marts"].items():
        assert entry["mode"] == b.MART_SPECS[name]["mode"]
        assert entry["columns"], name


# ── Neon (skipped without DATABASE_URL) ───────────────────────────────────────


def _has_database_url() -> bool:
    try:
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True))
    except ImportError:
        pass
    return bool(os.environ.get("DATABASE_URL"))


neon = pytest.mark.skipif(not _has_database_url(), reason="DATABASE_URL not set")


@neon
def test_sql_checksum_matches_python_mirror():
    from sqlalchemy import text

    with b.connect() as conn:
        cols = b._columns(conn, "backtest_summary")
        row = b._scalar_row(conn, b.build_checksum_sql("backtest_summary", cols))
        quoted = ", ".join(b.quote_ident(c) for c in cols)
        texts = [
            r[0]
            for r in conn.execute(
                text(f'SELECT t::text FROM (SELECT {quoted} FROM "public"."backtest_summary") t')
            )
        ]
    assert row[1] == b.combine_hashes(texts)


@neon
def test_us_marts_match_baseline():
    expected = b.load_baseline()
    with b.connect() as conn:
        actual = b.measure(
            conn,
            dt.date.fromisoformat(expected["cutoff"]),
            dt.date.fromisoformat(expected["window_start"]),
            previous=expected,
        )
    diff = b.compare(expected, actual)
    if diff["sources"]:
        pytest.skip(
            "source data changed since the baseline (price refresh); regenerate it "
            "with scripts/baseline/us_marts_baseline.py before comparing marts: "
            + "; ".join(diff["sources"])
        )
    assert diff["marts"] == [], "US marts differ from the baseline: " + "; ".join(diff["marts"])

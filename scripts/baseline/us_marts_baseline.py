"""Regression baseline of the existing US marts (lot L0e).

Records, for each US mart, a row count and an order-independent checksum of
its rows up to a fixed cut-off date. Only counts and checksums are written to
the baseline file: never row values (third-party data, public repository).

Comparison modes, stored per mart in the baseline file:

- ``cutoff``: rows whose date column lies in the closed window
  [window_start, cutoff] (for monthly marts, whole months inside it) are
  counted and checksummed. Rows in the window never depend on later data,
  and the window starts well inside the rolling 2-year price retention.
- ``full``: the whole mart is counted and checksummed (no date dependency).
- ``count``: the mart depends on the current date (rolling 7-day window or
  latest close); only its row count is compared.
- ``subset``: the mart depends on the current date, so its count varies from
  day to day; the check is that every one of its rows also exists in a
  reference mart (zero rows missing).

The source tables the marts are built from are fingerprinted the same way.
Prices are fully reloaded with ``auto_adjust=True`` on every refresh, so a
refresh legitimately changes historical values: when a source fingerprint
differs inside the window, the mart differences are reported as "source changed", not as a
regression, and the baseline has to be regenerated on the new data.

Usage (read-only queries; needs DATABASE_URL in the environment or .env):

    python3 scripts/baseline/us_marts_baseline.py --cutoff 2026-10-31
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = "public"
BASELINE_PATH = (
    Path(__file__).resolve().parents[2] / "tests" / "baseline" / "us_marts_baseline.json"
)

# Mart name -> how it is compared. "date_column" applies to cutoff mode;
# "monthly" means rows of the cut-off month itself are excluded because the
# last close of a month is only final once the month is over.
MART_SPECS: Dict[str, Dict[str, Any]] = {
    "daily_returns": {"mode": "cutoff", "date_column": "date"},
    "index_monthly_close": {"mode": "cutoff", "date_column": "month", "monthly": True},
    "whale_signals_history": {"mode": "cutoff", "date_column": "date"},
    "backtest_summary": {
        "mode": "count",
        "reason": "aggregates every backtest trade since the start of the rolling "
        "2-year price window, so its values move at each refresh",
    },
    "index_performance": {
        "mode": "count",
        "reason": "latest close and YTD anchor depend on CURRENT_DATE",
    },
    "top_movers": {"mode": "count", "reason": "rolling 7-day window on CURRENT_DATE"},
    "sector_top_movers": {
        "mode": "count",
        "reason": "rolling 7-day window on CURRENT_DATE",
    },
    "whale_signals": {
        "mode": "subset",
        "reference": "whale_signals_history",
        "reason": "rolling 7-day window on CURRENT_DATE; every row must exist "
        "in whale_signals_history",
    },
}

# Source tables fingerprinted alongside the marts (see module docstring).
SOURCE_SPECS: Dict[str, Dict[str, Any]] = {
    "stock_prices_raw": {"mode": "cutoff", "date_column": "Date"},
    "backtest_whale_signals": {"mode": "cutoff", "date_column": "signal_date"},
}

# The window starts this many days before the cut-off. Prices keep a rolling
# 2-year window, so rows older than that are deleted at each refresh; a start
# well inside the retention keeps the window valid for about 20 months.
WINDOW_DAYS = 90

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def quote_ident(name: str) -> str:
    """Quote a SQL identifier; reject anything that is not a plain name."""
    if not _IDENTIFIER.match(name):
        raise ValueError(f"unexpected identifier: {name!r}")
    return f'"{name}"'


def parse_cutoff(value: str) -> dt.date:
    return dt.date.fromisoformat(value)


def window_start(cutoff: dt.date, days: int = WINDOW_DAYS) -> dt.date:
    return cutoff - dt.timedelta(days=days)


def build_where(spec: Dict[str, Any], cutoff: dt.date, start: dt.date) -> str:
    """WHERE clause restricting a table to the closed window [start, cutoff].

    Monthly marts keep the months that start on or after the month of
    ``start`` and end before the month of the cut-off.
    """
    if spec["mode"] != "cutoff":
        return ""
    if start > cutoff:
        raise ValueError("window start is after the cut-off")
    column = quote_ident(spec["date_column"])
    lo, hi = start.isoformat(), cutoff.isoformat()
    if spec.get("monthly"):
        return (
            f"WHERE {column}::date >= DATE_TRUNC('month', DATE '{lo}')::date "
            f"AND {column}::date < DATE_TRUNC('month', DATE '{hi}')::date"
        )
    return f"WHERE {column}::date BETWEEN DATE '{lo}' AND DATE '{hi}'"


def build_checksum_sql(table: str, columns: List[str], where: str = "") -> str:
    """SQL returning (row_count, checksum) for the given columns of a table.

    Each row is cast to text and hashed with md5; the first 15 hex digits of
    each hash are summed. A sum does not depend on row order, and the result
    reveals nothing about the values. ``combine_hashes`` is the Python mirror.
    """
    if not columns:
        raise ValueError("at least one column is required")
    cols = ", ".join(quote_ident(c) for c in columns)
    return (
        "SELECT COUNT(*) AS row_count, "
        "COALESCE(SUM(('x' || SUBSTR(MD5(t::text), 1, 15))::bit(60)::bigint::numeric), 0)"
        "::text AS checksum "
        f"FROM (SELECT {cols} FROM {quote_ident(SCHEMA)}.{quote_ident(table)} {where}) t"
    ).replace("  ", " ")


def build_count_sql(table: str) -> str:
    return f"SELECT COUNT(*) AS row_count FROM {quote_ident(SCHEMA)}.{quote_ident(table)}"


def build_missing_sql(table: str, reference: str, columns: List[str]) -> str:
    """SQL counting rows of ``table`` absent from ``reference`` (same columns)."""
    cols = ", ".join(quote_ident(c) for c in columns)
    schema = quote_ident(SCHEMA)
    return (
        "SELECT COUNT(*) AS missing FROM ("
        f"SELECT {cols} FROM {schema}.{quote_ident(table)} "
        f"EXCEPT ALL SELECT {cols} FROM {schema}.{quote_ident(reference)}"
        ") d"
    )


def build_columns_sql(table: str) -> str:
    return (
        "SELECT column_name FROM information_schema.columns "
        f"WHERE table_schema = '{SCHEMA}' AND table_name = '{table}' "
        "ORDER BY ordinal_position"
    )


def combine_hashes(row_texts: Iterable[str]) -> str:
    """Python mirror of the SQL checksum, for rows already rendered as text."""
    total = 0
    for row in row_texts:
        total += int(hashlib.md5(row.encode("utf-8")).hexdigest()[:15], 16)
    return str(total)


def compare(expected: Dict[str, Any], actual: Dict[str, Any]) -> Dict[str, List[str]]:
    """Compare two baselines. Returns {"sources": [...], "marts": [...]} messages.

    Messages name the table and the field that differs, never values.
    """
    result: Dict[str, List[str]] = {"sources": [], "marts": []}
    for key in ("cutoff", "window_start"):
        if expected.get(key) != actual.get(key):
            result["marts"].append(f"{key} differs between the two baselines")
    for group in ("sources", "marts"):
        exp_tables = expected.get(group, {})
        act_tables = actual.get(group, {})
        for name, exp in sorted(exp_tables.items()):
            act = act_tables.get(name)
            if act is None:
                result[group].append(f"{name}: missing")
                continue
            if exp.get("mode") != act.get("mode"):
                result[group].append(f"{name}: comparison mode differs")
                continue
            mode = exp["mode"]
            if mode == "subset":
                if act.get("missing_from_reference") != 0:
                    result[group].append(
                        f"{name}: {act.get('missing_from_reference')} rows missing "
                        f"from {exp.get('reference')}"
                    )
                continue
            if exp.get("row_count") != act.get("row_count"):
                result[group].append(
                    f"{name}: row count {exp.get('row_count')} -> {act.get('row_count')}"
                )
            if mode in ("cutoff", "full") and exp.get("checksum") != act.get("checksum"):
                result[group].append(f"{name}: checksum differs")
    return result


# ── Database side (read-only) ─────────────────────────────────────────────────


def _scalar_row(conn: Any, sql: str) -> Any:
    from sqlalchemy import text

    return conn.execute(text(sql)).one()


def _columns(conn: Any, table: str) -> List[str]:
    from sqlalchemy import text

    cols = [r[0] for r in conn.execute(text(build_columns_sql(table)))]
    if not cols:
        raise RuntimeError(f"table {SCHEMA}.{table} not found")
    return cols


def measure_table(
    conn: Any,
    table: str,
    spec: Dict[str, Any],
    cutoff: dt.date,
    start: dt.date,
    columns: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Measure one table according to its spec. ``columns`` defaults to all."""
    columns = columns or _columns(conn, table)
    entry: Dict[str, Any] = {k: v for k, v in spec.items()}
    entry["columns"] = columns
    mode = spec["mode"]
    if mode in ("cutoff", "full"):
        row = _scalar_row(conn, build_checksum_sql(table, columns, build_where(spec, cutoff, start)))
        entry["row_count"] = int(row[0])
        entry["checksum"] = str(row[1])
    elif mode == "count":
        entry["row_count"] = int(_scalar_row(conn, build_count_sql(table))[0])
    elif mode == "subset":
        missing = _scalar_row(conn, build_missing_sql(table, spec["reference"], columns))
        entry["missing_from_reference"] = int(missing[0])
    else:
        raise ValueError(f"unknown mode {mode!r} for {table}")
    return entry


def measure(
    conn: Any, cutoff: dt.date, start: dt.date, previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Measure every source and mart. Reuses the column lists of ``previous``
    so columns added later by a refactor do not count as a difference."""
    previous = previous or {}
    result: Dict[str, Any] = {
        "cutoff": cutoff.isoformat(),
        "window_start": start.isoformat(),
        "schema": SCHEMA,
    }
    for group, specs in (("sources", SOURCE_SPECS), ("marts", MART_SPECS)):
        result[group] = {}
        for name, spec in specs.items():
            prev_cols = previous.get(group, {}).get(name, {}).get("columns")
            result[group][name] = measure_table(conn, name, spec, cutoff, start, prev_cols)
    return result


def connect() -> Any:
    """Read-only connection from DATABASE_URL (never printed)."""
    from dotenv import find_dotenv, load_dotenv
    from sqlalchemy import create_engine

    load_dotenv(find_dotenv(usecwd=True))
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    engine = create_engine(
        url.replace("postgresql://", "postgresql+psycopg2://", 1),
        connect_args={"options": "-c default_transaction_read_only=on"},
    )
    return engine.connect()


def load_baseline(path: Path = BASELINE_PATH) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_baseline(data: Dict[str, Any], path: Path = BASELINE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cutoff", required=True, type=parse_cutoff, help="YYYY-MM-DD")
    parser.add_argument(
        "--window-days", type=int, default=WINDOW_DAYS, help="days before the cut-off"
    )
    parser.add_argument("--output", type=Path, default=BASELINE_PATH)
    args = parser.parse_args(argv)
    with connect() as conn:
        data = measure(conn, args.cutoff, window_start(args.cutoff, args.window_days))
    data["generated_on"] = dt.date.today().isoformat()
    write_baseline(data, args.output)
    # Counts only: no values, no connection details.
    for group in ("sources", "marts"):
        for name, entry in data[group].items():
            print(f"{group}/{name}: mode={entry['mode']} rows={entry.get('row_count', '-')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

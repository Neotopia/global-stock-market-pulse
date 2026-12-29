"""Is every source of the refresh up to date? (rules: ingest/resilience.py)

Compares the last date stored in Neon with what the Monday and Wednesday runs should
have loaded. Used by .github/workflows/data-check.yml, which opens an issue and
relaunches a refresh when a source is late.

Prints a Markdown report and writes it to --body; adds `late=true|false` to
$GITHUB_OUTPUT. The report is public: source names and dates only.

Usage:
    python scripts/ops/check_freshness.py [--body report.md]
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from dateutil.easter import easter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ingest.yahoo_fundamentals import last_complete_snapshot  # noqa: E402

# Business days that may be missing between the last stored day and today (both
# excluded) before a source is late. €STR is published one business day later.
MAX_MISSING_DAYS = {"Prices (PEA)": 2, "Prices (US)": 2, "Exchange rates (ECB)": 2, "€STR (ECB)": 3}
FUNDAMENTALS = "Fundamentals"
FUNDAMENTALS_MAX_AGE = 9     # calendar days: weekly, retried at the second run of the week

QUERIES = {
    # median ticker: a few suspended stocks must not raise an alert
    "Prices (PEA)": "SELECT percentile_disc(0.5) WITHIN GROUP (ORDER BY last_date) "
                    "FROM pea_raw.ingestion_state WHERE active",
    "Prices (US)": 'SELECT max("Date")::date FROM public.stock_prices_raw WHERE "Close" IS NOT NULL',
    # the currency furthest behind
    "Exchange rates (ECB)": "SELECT min(d) FROM (SELECT max(date) AS d "
                            "FROM pea_raw.ecb_fx_daily_raw GROUP BY currency) c",
    "€STR (ECB)": "SELECT max(date) FROM pea_raw.estr_daily_raw",
}
SNAPSHOTS = ("SELECT snapshot_date, count(DISTINCT ticker) "
             "FROM pea_raw.fundamentals_snapshot_raw GROUP BY snapshot_date")


@dataclass
class Source:
    name: str
    last: date | None
    late: bool


def is_business_day(day: date) -> bool:
    """TARGET calendar (ECB); European exchanges close on the same main holidays."""
    holidays = {(1, 1), (5, 1), (12, 25), (12, 26)}
    moving = {easter(day.year) - timedelta(days=2), easter(day.year) + timedelta(days=1)}
    return day.weekday() < 5 and (day.month, day.day) not in holidays and day not in moving


def missing_days(last: date, today: date) -> int:
    """Business days strictly between `last` and `today`."""
    return sum(is_business_day(last + timedelta(days=i)) for i in range(1, (today - last).days))


def assess(last_dates: dict[str, date | None], snapshots: dict[date, int], today: date) -> list[Source]:
    out = [Source(name, last_dates.get(name),
                  last_dates.get(name) is None or missing_days(last_dates[name], today) > limit)
           for name, limit in MAX_MISSING_DAYS.items()]
    last = last_complete_snapshot(snapshots)
    out.append(Source(FUNDAMENTALS, last, last is None or (today - last).days > FUNDAMENTALS_MAX_AGE))
    return out


def report(sources: list[Source], today: date) -> str:
    lines = [f"Checked on {today} (UTC).", "", "| Source | Last data | State |", "|---|---|---|"]
    lines += [f"| {s.name} | {s.last or 'none'} | {'**late**' if s.late else 'up to date'} |"
              for s in sources]
    return "\n".join(lines) + "\n"


def read_dates(database_url: str) -> tuple[dict[str, date | None], dict[date, int]]:
    import psycopg2  # imported here so unit tests need no driver

    try:
        conn = psycopg2.connect(database_url, connect_timeout=30)
    except Exception as exc:  # never echo the message: it can contain the host
        sys.exit(f"connection failed ({type(exc).__name__})")
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            dates = {}
            for name, query in QUERIES.items():
                cur.execute(query)
                dates[name] = cur.fetchone()[0]
            cur.execute(SNAPSHOTS)
            return dates, dict(cur.fetchall())
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--body", type=Path)
    args = parser.parse_args(argv)
    if "DATABASE_URL" not in os.environ:
        from dotenv import load_dotenv

        load_dotenv()
    today = datetime.now(timezone.utc).date()
    sources = assess(*read_dates(os.environ["DATABASE_URL"]), today)
    text = report(sources, today)
    print(text)
    if args.body:
        args.body.write_text(text, encoding="utf-8")
    if output := os.environ.get("GITHUB_OUTPUT"):
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(f"late={str(any(s.late for s in sources)).lower()}\n")


if __name__ == "__main__":
    main()

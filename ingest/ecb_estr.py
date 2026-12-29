"""Euro short-term rate (€STR) from the ECB Data Portal (spec S15, gate G8 cleared 2026-11-28).

Series EST.B.EU000A2X2A25.WT: volume-weighted trimmed mean, unsecured overnight
borrowing, in percent per year, one value per TARGET2 business day since
2019-10-01. One small CSV download per run, incremental from the last stored
date, merged on date into `pea_raw.estr_daily_raw`.

    python -m ingest.ecb_estr            # incremental
    python -m ingest.ecb_estr --full     # whole history (merge, nothing dropped)
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
from collections.abc import Callable
from datetime import date, timedelta

from ingest.resilience import SourceUnavailable, accept_stored_data, get_with_retry

logger = logging.getLogger(__name__)

SERIES_KEY = "EST.B.EU000A2X2A25.WT"
API_URL = "https://data-api.ecb.europa.eu/service/data/EST/B.EU000A2X2A25.WT"
FIRST_PUBLICATION = date(2019, 10, 1)
LOOKBACK_DAYS = 7          # re-read the last week: the ECB may revise a recent value
MAX_AGE_DAYS = 7           # outage tolerated up to this age of the stored data (one missed run)
TABLE = "estr_daily_raw"
DATASET = "pea_raw"
PIPELINE = "ecb_estr"

COLUMNS = {
    "date": {"data_type": "date", "nullable": False},
    "rate_pct": {"data_type": "double", "nullable": False},
    "series_key": {"data_type": "text", "nullable": False},
}

# Downloads the CSV body for observations on or after `start` ("" when none).
Fetcher = Callable[[date], str]


def build_url(start: date) -> str:
    return f"{API_URL}?format=csvdata&detail=dataonly&startPeriod={start.isoformat()}"


def parse_csv(body: str) -> list[dict]:
    """ECB csvdata → rows {date, rate_pct, series_key}. Rows of another series
    or without a value are skipped; duplicates keep the last value."""
    rows: dict[date, dict] = {}
    for rec in csv.DictReader(io.StringIO(body or "")):
        if rec.get("KEY") != SERIES_KEY or not (rec.get("OBS_VALUE") or "").strip():
            continue
        day = date.fromisoformat(rec["TIME_PERIOD"].strip())
        rows[day] = {"date": day, "rate_pct": float(rec["OBS_VALUE"]), "series_key": SERIES_KEY}
    return [rows[d] for d in sorted(rows)]


def start_date(last_date: date | None, lookback: int = LOOKBACK_DAYS) -> date:
    """Full history on the first run, otherwise the last stored date minus a week."""
    if last_date is None:
        return FIRST_PUBLICATION
    return max(FIRST_PUBLICATION, last_date - timedelta(days=lookback))


def http_fetch(start: date, timeout: float = 30.0) -> str:
    """Real fetcher. A 404 means "no observation in the window", not an error."""
    resp = get_with_retry(build_url(start), source="ECB €STR", timeout=timeout,
                          headers={"Accept": "text/csv"})
    if resp.status_code == 404:
        return ""
    resp.raise_for_status()
    return resp.text


def make_pipeline(destination=None, pipelines_dir=None):
    import dlt

    from ingest.yahoo_prices import make_destination

    return dlt.pipeline(
        pipeline_name=PIPELINE,
        destination=destination if destination is not None else make_destination(),
        dataset_name=DATASET,
        pipelines_dir=pipelines_dir,
    )


def read_last_date(pipeline) -> date | None:
    try:
        with pipeline.sql_client() as client:
            table = client.make_qualified_table_name(TABLE)
            rows = client.execute_sql(f"SELECT max(date) FROM {table}")
    except Exception:  # noqa: BLE001 - table not created yet
        return None
    value = rows[0][0] if rows else None
    if value is None:
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def run_estr(pipeline=None, fetch: Fetcher = http_fetch, full: bool = False,
             today: date | None = None) -> int:
    """Download and merge; returns the number of rows sent to the destination.
    ECB down: 0 rows and a warning while the stored rates are recent, else an error."""
    import dlt

    pipeline = pipeline if pipeline is not None else make_pipeline()
    last = None if full else read_last_date(pipeline)
    start = start_date(last)
    try:
        rows = parse_csv(fetch(start))
    except SourceUnavailable as exc:
        accept_stored_data("ECB €STR", last, today or date.today(), MAX_AGE_DAYS, exc)
        return 0
    if rows:
        pipeline.run(dlt.resource(rows, name=TABLE, primary_key="date",
                                  write_disposition="merge", columns=COLUMNS))
    logger.info("€STR: %d rows from %s (last %s)", len(rows), start,
                rows[-1]["date"] if rows else "none")
    return len(rows)


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    load_dotenv()  # DATABASE_URL from the git-ignored .env
    parser = argparse.ArgumentParser(description="Load the daily €STR into pea_raw.estr_daily_raw.")
    parser.add_argument("--full", action="store_true", help="reload the whole history (merge)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run_estr(full=args.full)


if __name__ == "__main__":
    main()

"""ECB euro foreign exchange reference rates (dataset EXR, gate G8 cleared 2026-11-28).

Series EXR.D.<CUR>.EUR.SP00.A: units of <CUR> per 1 EUR, set by the ECB around
14:10 CET and published around 16:00 CET on TARGET2 business days. Primary FX
source for the EUR reporting currency; Yahoo EURxxx=X stays as fallback and
cross-check (see models/staging/stg_fx_rates.sql). One small CSV download per
currency and run, incremental from that currency's last stored date minus a
week, merged on (date, currency) into `pea_raw.ecb_fx_daily_raw`.

    python -m ingest.ecb_fx            # incremental
    python -m ingest.ecb_fx --full     # history since HISTORY_START (merge, nothing dropped)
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

# Non-EUR currencies the universe is quoted in (seeds/currency_quote_units.csv)
# that the ECB publishes. KWD has no ECB reference rate: Yahoo only.
CURRENCIES = ["USD", "GBP", "CHF", "SEK", "DKK", "NOK", "PLN", "CZK", "HUF",
              "RON", "ISK", "ZAR", "ILS"]
API_URL = "https://data-api.ecb.europa.eu/service/data/EXR"
HISTORY_START = date(2021, 12, 1)   # five years of history on the first run
LOOKBACK_DAYS = 7                   # re-read the last week: the ECB may correct a rate
MAX_AGE_DAYS = 7                    # outage tolerated up to this age of the stored data (one missed run)
TABLE = "ecb_fx_daily_raw"
DATASET = "pea_raw"
PIPELINE = "ecb_fx"

COLUMNS = {
    "date": {"data_type": "date", "nullable": False},
    "currency": {"data_type": "text", "nullable": False},
    "rate": {"data_type": "double", "nullable": False},
    "series_key": {"data_type": "text", "nullable": False},
}

# Downloads the CSV body of one currency for observations on or after `start` ("" when none).
Fetcher = Callable[[str, date], str]


def series_key(currency: str) -> str:
    return f"EXR.D.{currency}.EUR.SP00.A"


def build_url(currency: str, start: date) -> str:
    return (f"{API_URL}/D.{currency}.EUR.SP00.A"
            f"?format=csvdata&detail=dataonly&startPeriod={start.isoformat()}")


def parse_csv(body: str, currency: str) -> list[dict]:
    """ECB csvdata → rows {date, currency, rate, series_key} for `currency` only.
    Rows of another series, blank or non-positive values are skipped; duplicates
    keep the last value."""
    key = series_key(currency)
    rows: dict[date, dict] = {}
    for rec in csv.DictReader(io.StringIO(body or "")):
        value = (rec.get("OBS_VALUE") or "").strip()
        if rec.get("KEY") != key or not value or float(value) <= 0:
            continue
        day = date.fromisoformat(rec["TIME_PERIOD"].strip())
        rows[day] = {"date": day, "currency": currency, "rate": float(value), "series_key": key}
    return [rows[d] for d in sorted(rows)]


def start_date(last_date: date | None, lookback: int = LOOKBACK_DAYS) -> date:
    """History start on a currency's first run, otherwise its last stored date minus a week."""
    if last_date is None:
        return HISTORY_START
    return max(HISTORY_START, last_date - timedelta(days=lookback))


def http_fetch(currency: str, start: date, timeout: float = 60.0) -> str:
    """Real fetcher. A 404 means "no observation in the window", not an error."""
    resp = get_with_retry(build_url(currency, start), source="ECB FX", timeout=timeout,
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


def read_last_dates(pipeline) -> dict[str, date]:
    """Last stored date per currency ({} before the first load)."""
    try:
        with pipeline.sql_client() as client:
            table = client.make_qualified_table_name(TABLE)
            rows = client.execute_sql(f"SELECT currency, max(date) FROM {table} GROUP BY currency")
    except Exception:  # noqa: BLE001 - table not created yet
        return {}
    return {cur: d if isinstance(d, date) else date.fromisoformat(str(d)[:10])
            for cur, d in rows or [] if d is not None}


def run_fx(pipeline=None, fetch: Fetcher = http_fetch, full: bool = False,
           currencies: list[str] | None = None, today: date | None = None) -> int:
    """Download each currency and merge; returns the number of rows sent.
    ECB down: stop asking, load the currencies already read, then warn while the
    stored rates of the others are recent, else raise."""
    import dlt

    pipeline = pipeline if pipeline is not None else make_pipeline()
    last = {} if full else read_last_dates(pipeline)
    rows: list[dict] = []
    wanted = currencies or CURRENCIES
    outage, missed = None, []
    for i, cur in enumerate(wanted):
        start = start_date(last.get(cur))
        try:
            got = parse_csv(fetch(cur, start), cur)
        except SourceUnavailable as exc:
            outage, missed = exc, wanted[i:]
            break
        logger.info("ECB EUR%s: %d rows from %s (last %s)", cur, len(got), start,
                    got[-1]["date"] if got else "none")
        rows.extend(got)
    if rows:
        pipeline.run(dlt.resource(rows, name=TABLE, primary_key=["date", "currency"],
                                  write_disposition="merge", columns=COLUMNS))
    if outage:
        stored = [last.get(cur) for cur in missed]
        oldest = None if None in stored else min(stored)
        accept_stored_data(f"ECB FX ({', '.join(missed)})", oldest, today or date.today(),
                           MAX_AGE_DAYS, outage)
    return len(rows)


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    load_dotenv()  # DATABASE_URL from the git-ignored .env
    parser = argparse.ArgumentParser(description="Load ECB EUR reference rates into pea_raw.ecb_fx_daily_raw.")
    parser.add_argument("--full", action="store_true", help="reload since HISTORY_START (merge)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    run_fx(full=args.full)


if __name__ == "__main__":
    main()

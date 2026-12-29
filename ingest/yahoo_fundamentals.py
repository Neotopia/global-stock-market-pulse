"""Weekly Yahoo Finance fundamentals snapshot via yfinance (personal, non-commercial use only).

Table `pea_raw.fundamentals_snapshot_raw` (spec S7): one row per ticker and
snapshot_date, appended and never overwritten. A ticker already snapshotted on
the run date is skipped, so a rerun the same day sends no request for it.
A snapshot is due by age, not by weekday: GitHub can start a run many hours late.

Raw values stay in the private Neon database (decision G1). Unit cleaning
(dividend yield percent vs fraction) happens in dbt (`stg_fundamentals`); the
same rule lives here as pure functions so it is unit-tested.
"""
from __future__ import annotations

import logging
import statistics
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from ingest.batching import RateLimiter, batches
from ingest.resilience import OutageGuard, SourceUnavailable, accept_stored_data

logger = logging.getLogger(__name__)

SNAPSHOT_TABLE = "fundamentals_snapshot_raw"

# Yahoo `info` key -> raw column name.
NUMERIC_FIELDS = {
    "marketCap": "market_cap",
    "trailingPE": "trailing_pe",
    "forwardPE": "forward_pe",
    "dividendYield": "dividend_yield",
    "profitMargins": "profit_margins",
    "debtToEquity": "debt_to_equity",
    "returnOnEquity": "return_on_equity",
}
TEXT_FIELDS = {
    "sector": "sector",
    "industry": "industry",
    "country": "country",
    "currency": "currency",
    "quoteType": "quote_type",
}

# Returns yfinance's `Ticker(t).info` dict (one HTTP call per ticker).
InfoFetcher = Callable[[str], dict]


@dataclass
class FundamentalsSettings:
    batch_size: int = 50               # tickers per batch; one dlt load per batch
    requests_per_minute: float = 60.0  # client-side cap (Ticker.info = one call)
    batch_pause: float = 5.0           # seconds between batches
    pipeline_name: str = "yahoo_fundamentals"
    dataset_name: str = "pea_raw"
    universe_table: str = "public.dim_asset"


@dataclass
class FundamentalsReport:
    requests_sent: int = 0
    rows_loaded: int = 0
    skipped: list[str] = field(default_factory=list)   # already snapshotted today
    no_data: list[str] = field(default_factory=list)   # answered, but no usable field
    failed: list[str] = field(default_factory=list)    # request raised
    to_retry: list[str] = field(default_factory=list)  # no answer at the first pass


# ── Pure logic ────────────────────────────────────────────────────────────────

SNAPSHOT_DUE_DAYS = 6        # weekly, with one day of margin for runs that start early or late
MAX_AGE_DAYS = 14            # outage tolerated up to this age of the last complete snapshot
COMPLETE_SHARE = 0.8         # a snapshot below this share of the largest one is partial


def last_complete_snapshot(counts: dict[date, int]) -> date | None:
    """Latest snapshot date holding enough tickers; a run cut half-way does not count."""
    if not counts:
        return None
    floor = COMPLETE_SHARE * max(counts.values())
    return max(day for day, n in counts.items() if n >= floor)


def fundamentals_due(last_snapshot: date | None, today: date) -> bool:
    return last_snapshot is None or (today - last_snapshot).days >= SNAPSHOT_DUE_DAYS


# Dividend yield: depending on the yfinance/Yahoo version, `dividendYield` comes
# either as a fraction (0.025 = 2.5 %) or as a percent (2.5). The unit is the same
# for every ticker of one snapshot, so it is detected per snapshot_date from the
# median of the positive values: real yields sit around 1-5 %, so a median above
# PERCENT_MEDIAN_THRESHOLD (0.2, i.e. 20 % if read as a fraction) means percent.
# Values are then divided by 100. stg_fundamentals applies the same rule in SQL.
PERCENT_MEDIAN_THRESHOLD = 0.2


def detect_dividend_yield_unit(values: Iterable[float | None]) -> str:
    """'percent' or 'fraction' for one snapshot's dividend yields."""
    positive = [float(v) for v in values if v is not None and float(v) > 0]
    if not positive:
        return "fraction"
    return "percent" if statistics.median(positive) > PERCENT_MEDIAN_THRESHOLD else "fraction"


def normalise_dividend_yield(value: float | None, unit: str) -> float | None:
    """Dividend yield as a fraction."""
    if value is None:
        return None
    if unit not in ("percent", "fraction"):
        raise ValueError(f"unknown unit {unit!r}")
    return float(value) / 100 if unit == "percent" else float(value)


def _number(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if out != out or out in (float("inf"), float("-inf")) else out  # NaN, inf


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def info_to_row(ticker: str, info: dict | None, snapshot_date: date,
                fetched_at: datetime, source_version: str) -> dict | None:
    """One raw row, or None when Yahoo returned none of the wanted fields
    (typical for an ETF without fundamentals, or an unknown ticker)."""
    info = info or {}
    row: dict = {"ticker": ticker, "snapshot_date": snapshot_date}
    row.update({col: _number(info.get(key)) for key, col in NUMERIC_FIELDS.items()})
    row.update({col: _text(info.get(key)) for key, col in TEXT_FIELDS.items()})
    wanted = list(NUMERIC_FIELDS.values()) + ["sector", "industry", "country", "currency"]
    if all(row[c] is None for c in wanted):
        return None
    row["fetched_at"] = fetched_at
    row["source_version"] = source_version
    return row


def collect_batch(tickers: Sequence[str], already: set[str], snapshot_date: date,
                  fetch: InfoFetcher, limiter: RateLimiter, report: FundamentalsReport,
                  source_version: str, now: Callable[[], datetime],
                  guard: OutageGuard | None = None) -> list[dict]:
    """Fetch one batch; tickers in `already` (snapshotted that date) send no request.

    With a `guard` (first pass), a ticker without data goes to `report.to_retry`; the
    batch stops when the guard finds the source down. An empty answer counts as a
    failure there: yfinance returns one, without an error, on an HTTP 5xx."""
    rows: list[dict] = []
    for ticker in tickers:
        if ticker in already:
            report.skipped.append(ticker)
            continue
        limiter.acquire()
        report.requests_sent += 1
        error, row = False, None
        try:
            row = info_to_row(ticker, fetch(ticker), snapshot_date, now(), source_version)
        except Exception as exc:  # noqa: BLE001 - one bad ticker must not stop the run
            logger.warning("%s: info failed (%s)", ticker, type(exc).__name__)
            error = True
        if row is None:
            if guard is None:
                (report.failed if error else report.no_data).append(ticker)
                continue
            report.to_retry.append(ticker)
            guard.failed()
            if guard.down:
                break
            continue
        if guard is not None:
            guard.answered()
        rows.append(row)
    report.rows_loaded += len(rows)
    return rows


def check_snapshot(report: FundamentalsReport) -> None:
    """A run that sent requests but loaded nothing is a failure (blocked, or API change)."""
    if report.requests_sent > 0 and report.rows_loaded == 0:
        raise RuntimeError(
            f"fundamentals: {report.requests_sent} requests sent but 0 rows loaded"
        )


# ── I/O ───────────────────────────────────────────────────────────────────────

def yfinance_info(ticker: str) -> dict:
    import yfinance as yf  # lazy: keeps importing ingest free of yfinance side effects

    return yf.Ticker(ticker).info


def yfinance_version() -> str:
    try:
        import yfinance as yf

        return f"yfinance {yf.__version__}"
    except Exception:  # noqa: BLE001
        return "yfinance unknown"


SNAPSHOT_COLUMNS = {
    "ticker": {"data_type": "text", "nullable": False},
    "snapshot_date": {"data_type": "date", "nullable": False},
    **{col: {"data_type": "double"} for col in NUMERIC_FIELDS.values()},
    **{col: {"data_type": "text"} for col in TEXT_FIELDS.values()},
    "fetched_at": {"data_type": "timestamp"},
    "source_version": {"data_type": "text"},
}


def make_pipeline(destination=None, settings: FundamentalsSettings | None = None,
                  pipelines_dir=None):
    import dlt

    from ingest.yahoo_prices import make_destination

    settings = settings or FundamentalsSettings()
    return dlt.pipeline(
        pipeline_name=settings.pipeline_name,
        destination=destination if destination is not None else make_destination(),
        dataset_name=settings.dataset_name,
        pipelines_dir=pipelines_dir,
    )


def read_universe(pipeline, table: str) -> list[str]:
    """Stocks first, then ETFs (kept only when Yahoo answers with fundamentals)."""
    with pipeline.sql_client() as client:
        rows = client.execute_sql(
            f"SELECT ticker FROM {table} WHERE asset_type IN ('stock', 'etf') "
            "AND ticker IS NOT NULL ORDER BY asset_type DESC, ticker"
        )
    return list(dict.fromkeys(r[0] for r in rows or []))


def read_snapshotted(pipeline, snapshot_date: date) -> set[str]:
    """Tickers already in the snapshot table for that date (empty on the first run)."""
    try:
        with pipeline.sql_client() as client:
            table = client.make_qualified_table_name(SNAPSHOT_TABLE)
            rows = client.execute_sql(
                f"SELECT DISTINCT ticker FROM {table} WHERE snapshot_date = %s", snapshot_date
            )
    except Exception:  # noqa: BLE001 - table not created yet
        return set()
    return {r[0] for r in rows or []}


def read_snapshot_counts(pipeline) -> dict[date, int]:
    """Tickers per snapshot date ({} before the first run)."""
    try:
        with pipeline.sql_client() as client:
            table = client.make_qualified_table_name(SNAPSHOT_TABLE)
            rows = client.execute_sql(
                f"SELECT snapshot_date, count(DISTINCT ticker) FROM {table} GROUP BY snapshot_date"
            )
    except Exception:  # noqa: BLE001 - table not created yet
        return {}
    return {d if isinstance(d, date) else date.fromisoformat(str(d)[:10]): n for d, n in rows or []}


def load_rows(pipeline, rows: list[dict]) -> None:
    import dlt

    pipeline.run(dlt.resource(rows, name=SNAPSHOT_TABLE, write_disposition="append",
                              columns=SNAPSHOT_COLUMNS))


def run_fundamentals(
    tickers: Sequence[str] | None = None, *, pipeline=None, fetch: InfoFetcher = yfinance_info,
    today: date | None = None, settings: FundamentalsSettings | None = None,
    clock: Callable[[], float] | None = None, sleep: Callable[[float], None] | None = None,
    now: Callable[[], datetime] | None = None,
) -> FundamentalsReport:
    """Snapshot fundamentals for `tickers` (default: stocks and ETFs of dim_asset)."""
    settings = settings or FundamentalsSettings()
    today = today or datetime.now(timezone.utc).date()
    sleep = sleep or time.sleep
    now = now or (lambda: datetime.now(timezone.utc))
    pipeline = pipeline if pipeline is not None else make_pipeline(settings=settings)
    universe = list(tickers) if tickers is not None else read_universe(pipeline, settings.universe_table)
    limiter = RateLimiter(settings.requests_per_minute, clock=clock or time.monotonic, sleep=sleep)
    already = read_snapshotted(pipeline, today)
    version = yfinance_version()
    report = FundamentalsReport()
    guard = OutageGuard("Yahoo fundamentals", sleep=sleep)

    def load(tickers: Sequence[str], guard: OutageGuard | None) -> None:
        for index, batch in enumerate(batches(tickers, settings.batch_size)):
            if index > 0 and settings.batch_pause > 0:
                sleep(settings.batch_pause)
            rows = collect_batch(batch, already, today, fetch, limiter, report, version, now, guard)
            if rows:
                load_rows(pipeline, rows)
            if guard is not None and guard.down:
                return

    load(universe, guard)
    if not guard.down:
        load(list(report.to_retry), None)   # second and last chance

    logger.info(
        "fundamentals %s: %d tickers, %d requests, %d rows, %d skipped, %d no data, %d failed",
        today, len(universe), report.requests_sent, report.rows_loaded, len(report.skipped),
        len(report.no_data), len(report.failed),
    )
    if guard.down:
        last = last_complete_snapshot(read_snapshot_counts(pipeline))
        accept_stored_data("Yahoo fundamentals", last, today, MAX_AGE_DAYS,
                           SourceUnavailable("Yahoo fundamentals unavailable"))
        return report
    check_snapshot(report)
    return report

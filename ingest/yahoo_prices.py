"""Yahoo Finance OHLCV prices via yfinance (personal, non-commercial use only)."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
import re
from os import environ

import pandas as pd

from ingest.batching import RateLimiter, batches
from ingest.resilience import OutageGuard, SourceUnavailable, accept_stored_data
from ingest.state import (
    LOOKBACK_SESSIONS,
    TickerState,
    check_rows_loaded,
    full_history_start,
    is_up_to_date,
    next_start,
    record_result,
)

# Global market indices — one per geographic zone (US, France, UK, Japan, India),
# downloaded exactly like equities.
INDICES = ["^GSPC", "^FCHI", "^FTSE", "^N225", "^BSESN"]

# Daily EUR cross rates for converting non-EUR prices (S14). Yahoo quotes
# `EURXXX=X` as units of XXX per 1 EUR, so price_eur = price_local / rate.
FX_TICKERS = ["EURUSD=X", "EURGBP=X", "EURCHF=X", "EURSEK=X", "EURDKK=X", "EURNOK=X", "EURPLN=X"]


def to_long(df: pd.DataFrame) -> pd.DataFrame:
    """Reshape yfinance's wide (metric × ticker) frame to one row per (date, ticker)."""
    df = df.stack(level=1, future_stack=True).reset_index()
    df.columns.name = None
    if "level_1" in df.columns:
        df = df.rename(columns={"level_1": "Ticker"})
    return df


def download_prices(tickers: list[str], start: date, end: date) -> pd.DataFrame:
    """Download OHLCV data from Yahoo Finance in long format.

    auto_adjust=True: prices adjusted for splits and dividends, so a 2-for-1 split
    does not look like a -50% drop. threads=False avoids SQLite cache lock errors on Mac.
    """
    import yfinance as yf  # lazy: keeps importing ingest free of yfinance side effects

    df = yf.download(" ".join(tickers), start=start, end=end, threads=False, auto_adjust=True)
    return to_long(df)


US_WAITS = (60.0, 180.0)     # seconds before each new attempt
US_MIN_SHARE = 0.8           # below this share of tickers with a price, Yahoo is failing


def download_complete_prices(tickers: list[str], start: date, end: date, *,
                             download: Callable = download_prices,
                             sleep: Callable[[float], None] = time.sleep) -> pd.DataFrame:
    """`download`, retried until most tickers have prices, else SourceUnavailable.

    In an outage yf.download returns empty prices without any error, and the result
    replaces the whole stock_prices_raw table: it must be checked before the load.
    """
    problem, cause = "", None
    for wait in (0.0, *US_WAITS):
        if wait:
            sleep(wait)
        try:
            df = download(tickers, start, end)
            priced = df.loc[df["Close"].notna(), "Ticker"].nunique() if "Close" in df else 0
            if priced >= US_MIN_SHARE * len(tickers):
                return df
            problem = f"{priced} of {len(tickers)} tickers with prices"
        except Exception as exc:  # noqa: BLE001 - retried, then raised below
            problem, cause = type(exc).__name__, exc
        logger.warning("US prices: download incomplete (%s)", problem)
    raise SourceUnavailable(f"US prices unavailable ({problem}): stored table kept") from cause


# ── Incremental long-term prices with dlt (specs S2 and S3) ───────────────────
# An additional step: stock_prices_raw above is still replaced exactly as before.
# Tables (dataset `pea_raw`), history never dropped:
#   prices_daily_raw       unadjusted OHLCV (auto_adjust=False) plus adj_close
#   corporate_actions_raw  dividends and splits
#   ingestion_state        per ticker: last date loaded, failures, active flag

logger = logging.getLogger(__name__)

# Stocks and ETFs of the dbt mart dim_asset (STOXX 600 + PEA ETF seed) feed the
# dlt universe. dbt builds it in the same scheduled run, before the dlt step.
ASSET_TABLE = "public.dim_asset"

PRICES_TABLE = "prices_daily_raw"
ACTIONS_TABLE = "corporate_actions_raw"
STATE_TABLE = "ingestion_state"
MAX_AGE_DAYS = 7             # outage tolerated up to this age of the stored prices (one missed run)

# Downloads one ticker between two dates (end inclusive) and returns
# yfinance's history frame: Open, High, Low, Close, Adj Close, Volume,
# Dividends, Stock Splits, indexed by session.
Fetcher = Callable[[str, date, date], pd.DataFrame]


@dataclass
class PricesSettings:
    batch_size: int = 50               # tickers per batch; one dlt load per batch
    requests_per_minute: float = 60.0  # client-side cap, validated by F1
    batch_pause: float = 5.0           # seconds between batches
    lookback_sessions: int = LOOKBACK_SESSIONS
    pipeline_name: str = "yahoo_prices"
    dataset_name: str = "pea_raw"


@dataclass
class RunReport:
    requests_sent: int = 0
    rows_loaded: int = 0
    up_to_date: list[str] = field(default_factory=list)
    inactive: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    deactivated: list[str] = field(default_factory=list)
    to_retry: list[str] = field(default_factory=list)   # no data at the first pass


def select_universe(base: Iterable[str], asset_tickers: Iterable[str]) -> list[str]:
    """Tickers for the dlt load, deduplicated in order: the US base (SPDR seeds +
    indices), the FX rates, then the stocks and ETFs of dim_asset.

    Raises RuntimeError when `asset_tickers` is empty: an empty dim_asset means a
    broken build, and loading only the small US universe would hide it."""
    assets = [t for t in asset_tickers if t]
    if not assets:
        raise RuntimeError(
            f"{ASSET_TABLE} returned no stock or ETF ticker: refusing to run the dlt "
            "load on the US base alone (run dbt build first)"
        )
    return list(dict.fromkeys([*base, *FX_TICKERS, *assets]))


def read_asset_tickers(pipeline, table: str = ASSET_TABLE) -> list[str]:
    """Yahoo tickers of the stocks and ETFs in dim_asset. An unreachable database
    or a missing table raises RuntimeError (no silent fallback)."""
    try:
        with pipeline.sql_client() as client:
            rows = client.execute_sql(
                f"SELECT ticker FROM {table} WHERE asset_type IN ('stock', 'etf') "
                "AND ticker IS NOT NULL ORDER BY asset_type DESC, ticker"
            )
    except Exception as exc:  # noqa: BLE001 - re-raised with context
        raise RuntimeError(f"cannot read the dlt universe from {table}: {exc}") from exc
    return list(dict.fromkeys(r[0] for r in rows or []))


def build_universe(base: Iterable[str], pipeline, table: str = ASSET_TABLE) -> list[str]:
    """US base + FX + dim_asset stocks and ETFs, read from the database."""
    return select_universe(base, read_asset_tickers(pipeline, table))


@dataclass
class UniverseSummary:
    total: int
    base: int
    fx: int
    assets: int
    new: int           # never loaded: 5-year history on the next run
    known: int         # already in ingestion_state: incremental


def summarize_universe(universe: Sequence[str], base: Iterable[str], asset_tickers: Iterable[str],
                       states: dict[str, TickerState]) -> UniverseSummary:
    """Counts only, for the dry run."""
    new = sum(1 for t in universe if t not in states or states[t].last_date is None)
    return UniverseSummary(len(universe), len(set(base)), len(FX_TICKERS),
                           len(set(asset_tickers)), new, len(universe) - new)


def yfinance_history(ticker: str, start: date, end: date) -> pd.DataFrame:
    """Real fetcher: one request per ticker, raw prices plus actions."""
    import yfinance as yf

    return yf.Ticker(ticker).history(
        start=start, end=end + timedelta(days=1), auto_adjust=False, actions=True,
        raise_errors=True,
    )


def _num(value):
    return None if pd.isna(value) else float(value)


def frame_to_rows(ticker: str, frame: pd.DataFrame) -> tuple[list[dict], list[dict]]:
    """Split a history frame into price rows and corporate-action rows."""
    prices: list[dict] = []
    actions: list[dict] = []
    if frame is None or frame.empty:
        return prices, actions
    for ts, row in frame.iterrows():
        day = pd.Timestamp(ts).date()
        if all(pd.isna(row.get(c)) for c in ("Open", "High", "Low", "Close")):
            continue
        volume = row.get("Volume")
        prices.append({
            "ticker": ticker, "date": day,
            "open": _num(row.get("Open")), "high": _num(row.get("High")),
            "low": _num(row.get("Low")), "close": _num(row.get("Close")),
            "adj_close": _num(row.get("Adj Close")),
            "volume": None if pd.isna(volume) else int(volume),
        })
        for column, kind in (("Dividends", "dividend"), ("Stock Splits", "split")):
            value = row.get(column)
            if value is not None and not pd.isna(value) and value != 0:
                actions.append({"ticker": ticker, "date": day, "action_type": kind,
                                "value": float(value)})
    return prices, actions


def collect_batch(
    tickers: Sequence[str], states: dict[str, TickerState], today: date, fetch: Fetcher,
    limiter: RateLimiter, report: RunReport, full_refresh: bool = False,
    lookback: int = LOOKBACK_SESSIONS, guard: OutageGuard | None = None,
) -> tuple[list[dict], list[dict], list[TickerState]]:
    """Download one batch. Up-to-date and inactive tickers send no request
    (unless `full_refresh`, which reloads the full history).

    With a `guard` (first pass), a ticker without data goes to `report.to_retry` and its
    failure is not counted; the batch stops when the guard finds the source down."""
    prices: list[dict] = []
    actions: list[dict] = []
    new_states: list[TickerState] = []
    for ticker in tickers:
        state = states.get(ticker, TickerState(ticker))
        if full_refresh:
            state = TickerState(ticker, None, 0, True)
            start = full_history_start(today)
        elif not state.active:
            report.inactive.append(ticker)
            continue
        elif is_up_to_date(state, today):
            report.up_to_date.append(ticker)
            continue
        else:
            start = next_start(state, today, lookback)
        limiter.acquire()
        report.requests_sent += 1
        try:
            p, a = frame_to_rows(ticker, fetch(ticker, start, today))
        except Exception as exc:  # noqa: BLE001 - one bad ticker must not stop the run
            logger.warning("%s: download failed (%s)", ticker, type(exc).__name__)
            p, a = [], []
        if guard is not None:
            if p:
                guard.answered()
            else:
                report.to_retry.append(ticker)
                guard.failed()
                if guard.down:
                    break
                continue
        new = record_result(state, len(p), max((r["date"] for r in p), default=None))
        if not p:
            report.failed.append(ticker)
            if state.active and not new.active:
                report.deactivated.append(ticker)
        prices += p
        actions += a
        report.rows_loaded += len(p)
        new_states.append(new)
    return prices, actions, new_states


# ── dlt plumbing ──────────────────────────────────────────────────────────────

def unpooled_url(url: str) -> str:
    """Neon's pooler (PgBouncer) rejects the search_path startup option that dlt
    sends, so dlt connects to the direct endpoint: same host without "-pooler"."""
    return re.sub(r"(@[^/@]*?)-pooler\.", r"\1.", url, count=1)


def make_destination():
    """Postgres/Neon from DATABASE_URL (direct endpoint), else from the
    git-ignored .dlt/secrets.toml ([destination.postgres.credentials])."""
    import dlt

    url = environ.get("DATABASE_URL")
    return dlt.destinations.postgres(credentials=unpooled_url(url)) if url else dlt.destinations.postgres()


def make_pipeline(destination=None, settings: PricesSettings | None = None, pipelines_dir=None):
    import dlt

    settings = settings or PricesSettings()
    return dlt.pipeline(
        pipeline_name=settings.pipeline_name,
        destination=destination if destination is not None else make_destination(),
        dataset_name=settings.dataset_name,
        pipelines_dir=pipelines_dir,
    )


def read_states(pipeline) -> dict[str, TickerState]:
    """Current ingestion_state from the destination (empty on the first run)."""
    try:
        with pipeline.sql_client() as client:
            table = client.make_qualified_table_name(STATE_TABLE)
            rows = client.execute_sql(
                f"SELECT ticker, last_date, consecutive_failures, active FROM {table}"
            )
    except Exception:  # noqa: BLE001 - table or dataset not created yet
        return {}
    return {
        r[0]: TickerState(r[0], pd.Timestamp(r[1]).date() if r[1] is not None else None,
                          int(r[2]), bool(r[3]))
        for r in rows or []
    }


PRICE_COLUMNS = {
    "ticker": {"data_type": "text", "nullable": False},
    "date": {"data_type": "date", "nullable": False},
    "open": {"data_type": "double"}, "high": {"data_type": "double"},
    "low": {"data_type": "double"}, "close": {"data_type": "double"},
    "adj_close": {"data_type": "double"}, "volume": {"data_type": "bigint"},
}
ACTION_COLUMNS = {
    "ticker": {"data_type": "text", "nullable": False},
    "date": {"data_type": "date", "nullable": False},
    "action_type": {"data_type": "text", "nullable": False},
    "value": {"data_type": "double"},
}
STATE_COLUMNS = {
    "ticker": {"data_type": "text", "nullable": False},
    "last_date": {"data_type": "date"},
    "consecutive_failures": {"data_type": "bigint"},
    "active": {"data_type": "bool"},
    "updated_at": {"data_type": "date"},
}


def load_batch(pipeline, prices: list[dict], actions: list[dict], states: list[dict]) -> None:
    """Merge one batch into the three tables (upsert on the primary keys)."""
    import dlt

    resources = [
        dlt.resource(prices, name=PRICES_TABLE, primary_key=("ticker", "date"),
                     write_disposition="merge", columns=PRICE_COLUMNS),
        dlt.resource(actions, name=ACTIONS_TABLE, primary_key=("ticker", "date", "action_type"),
                     write_disposition="merge", columns=ACTION_COLUMNS),
        dlt.resource(states, name=STATE_TABLE, primary_key="ticker",
                     write_disposition="merge", columns=STATE_COLUMNS),
    ]
    pipeline.run(resources)


def run_prices(
    tickers: Sequence[str], *, pipeline=None, fetch: Fetcher = yfinance_history,
    today: date | None = None, settings: PricesSettings | None = None,
    full_refresh_ticker: str | None = None,
    clock: Callable[[], float] | None = None, sleep: Callable[[float], None] | None = None,
) -> RunReport:
    """Incremental load of `tickers` (or a 5-year reload of one ticker).

    Two passes: tickers without data are asked again at the end, and only then count as
    failed. If Yahoo is down, the load stops and no failure is counted (five failures
    deactivate a ticker): stored prices are kept while recent enough, else it raises.
    Raises RuntimeError when requests were sent on a trading day but 0 rows came back.
    """
    settings = settings or PricesSettings()
    today = today or date.today()
    sleep = sleep or time.sleep
    pipeline = pipeline if pipeline is not None else make_pipeline(settings=settings)
    limiter = RateLimiter(settings.requests_per_minute, clock=clock or time.monotonic, sleep=sleep)
    states = read_states(pipeline)
    universe = [full_refresh_ticker] if full_refresh_ticker else list(tickers)
    report = RunReport()
    guard = OutageGuard("Yahoo prices", sleep=sleep)

    def load(tickers: Sequence[str], guard: OutageGuard | None) -> None:
        for index, batch in enumerate(batches(tickers, settings.batch_size)):
            if index > 0 and settings.batch_pause > 0:
                sleep(settings.batch_pause)
            prices, actions, new_states = collect_batch(
                batch, states, today, fetch, limiter, report,
                full_refresh=full_refresh_ticker is not None,
                lookback=settings.lookback_sessions, guard=guard,
            )
            if new_states:
                load_batch(pipeline, prices, actions, [s.as_row(today) for s in new_states])
            if guard is not None and guard.down:
                return

    load(universe, guard)
    if not guard.down:
        load(list(report.to_retry), None)

    logger.info(
        "dlt prices: %d requests, %d rows, %d up to date, %d inactive, %d failed, %d deactivated",
        report.requests_sent, report.rows_loaded, len(report.up_to_date), len(report.inactive),
        len(report.failed), len(report.deactivated),
    )
    if report.deactivated:
        logger.warning("Deactivated after repeated failures: %s", ", ".join(report.deactivated))
    if guard.down:
        last = max((s.last_date for s in states.values() if s.last_date), default=None)
        accept_stored_data("Yahoo prices", last, today, MAX_AGE_DAYS,
                           SourceUnavailable("Yahoo prices unavailable"))
        return report
    check_rows_loaded(report.rows_loaded, report.requests_sent, today)
    if universe and len(report.inactive) == len(universe):
        # After an outage long enough to deactivate everything, later runs send no
        # request and would otherwise pass quietly with no new data.
        raise RuntimeError(
            f"every ticker of the universe ({len(universe)}) is inactive: "
            "reactivate them with --full-refresh once Yahoo answers again"
        )
    return report

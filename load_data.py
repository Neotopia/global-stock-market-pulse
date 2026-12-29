"""
Ingestion pipeline — Bronze layer
===================================
Loads raw market data into PostgreSQL from three sources:

  1. SPDR ETF holdings  — top 5 stocks per sector (XLK, XLF, XLV, XLY, XLE)
                          downloaded from SSGA's official daily Excel files.
  2. Finviz screener    — 5 most volatile S&P 500 / NASDAQ 100 stocks of the day
                          + 5 stocks with the strongest analyst buy consensus.
  3. Yahoo Finance      — OHLCV prices for all tickers above (rolling 2-year window)
                          via yfinance; indices (^GSPC, ^FCHI, ^FTSE, ^N225, ^BSESN)
                          are downloaded the same way.

Output tables in PostgreSQL:
  - stock_prices_raw   : one row per (date, ticker) — replaced on every run
  - ticker_news_raw    : latest Finviz headlines for the volatile tickers

Orchestrator only: per-source code lives in the ingest/ package.

An additional, separate step loads long-term prices incrementally with dlt
(prices_daily_raw, corporate_actions_raw, ingestion_state in dataset pea_raw):

  python3 load_data.py --dlt-prices [--batch-size 50] [--dry-run]
  python3 load_data.py --full-refresh TICKER    # reload 5 years for one ticker

Weekly fundamentals snapshot (pea_raw.fundamentals_snapshot_raw, appended):

  python3 load_data.py --fundamentals            # always runs
  python3 load_data.py --fundamentals-if-due     # only if the last one is 6+ days old

Run with: python3 load_data.py
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from dateutil.relativedelta import relativedelta
from dotenv import load_dotenv

from ingest.db import load_to_postgres, make_engine
from ingest.finviz import get_analyst_buys, get_finviz_volatile, load_news_to_postgres
from ingest.spdr import SEEDS_MAX_AGE, SEEDS_PATH, get_static_tickers, refresh_seeds_csv
from ingest.yahoo_fundamentals import (FundamentalsSettings, fundamentals_due, last_complete_snapshot,
                                       read_snapshot_counts, run_fundamentals)
from ingest.yahoo_fundamentals import make_pipeline as make_fundamentals_pipeline
from ingest.yahoo_prices import (
    INDICES,
    PricesSettings,
    build_universe,
    download_complete_prices,
    download_prices,
    make_pipeline,
    read_asset_tickers,
    read_states,
    run_prices,
    select_universe,
    summarize_universe,
)

load_dotenv()  # Load DATABASE_URL from .env (never committed — see .gitignore)

# ── Logging ────────────────────────────────────────────────────────────────────

Path("logs").mkdir(exist_ok=True)  # created at runtime, ignored by git (see .gitignore)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s — %(levelname)s — %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/load_data.log", mode="a", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

__all__ = [
    "INDICES", "SEEDS_MAX_AGE", "SEEDS_PATH", "assemble_tickers", "download_prices",
    "get_analyst_buys", "get_finviz_volatile", "get_static_tickers", "load_news_to_postgres",
    "load_to_postgres", "main", "refresh_seeds_csv", "cli", "run_dlt_prices",
    "run_fundamentals",
]


def assemble_tickers(static: list[str], volatile: list[str], analyst: list[str]) -> list[str]:
    """Union of all ticker sources plus indices, deduplicated (order not guaranteed)."""
    return list(set(static + volatile + analyst + INDICES))


# ── Entrypoint ─────────────────────────────────────────────────────────────────

def main() -> None:
    end_date   = date.today()
    start_date = end_date - relativedelta(years=2)  # rolling 2-year window
    engine     = make_engine()  # DATABASE_URL, psycopg2 driver forced

    # ── 0. Refresh seeds if missing or older than SEEDS_MAX_AGE days ──────────
    seeds_age = (
        (datetime.now() - datetime.fromtimestamp(SEEDS_PATH.stat().st_mtime)).days
        if SEEDS_PATH.exists() else SEEDS_MAX_AGE + 1
    )
    if seeds_age > SEEDS_MAX_AGE:
        logger.info("seeds/tickers.csv is %d days old — refreshing from SSGA...", seeds_age)
        refresh_seeds_csv()

    # ── 1. Ticker selection (3 sources) ───────────────────────────────────────
    static_tickers  = get_static_tickers()          # seeds/tickers.csv — stable SPDR universe
    finviz_tickers  = get_finviz_volatile(n=5)      # S&P 500 + NASDAQ 100 biggest movers
    analyst_tickers = get_analyst_buys(n=5)         # Strong Buy consensus from Wall Street
    all_tickers     = assemble_tickers(static_tickers, finviz_tickers, analyst_tickers)

    logger.info(
        "%d tickers total — %d indices · %d SPDR · %d volatile · %d analyst buys",
        len(all_tickers), len(INDICES), len(static_tickers),
        len(finviz_tickers), len(analyst_tickers),
    )

    # ── 2. Download prices ────────────────────────────────────────────────────
    try:
        df = download_complete_prices(all_tickers, start_date, end_date)
    except Exception as e:
        logger.error("Download failed: %s", e)
        raise

    # ── 3. Load prices to PostgreSQL ──────────────────────────────────────────
    try:
        load_to_postgres(df, engine)
        logger.info("%d rows loaded — %s → %s", len(df), start_date, end_date)
    except Exception as e:
        logger.error("Database load failed: %s", e)
        raise

    # ── 4. Load news for volatile tickers ─────────────────────────────────────
    if finviz_tickers:
        load_news_to_postgres(finviz_tickers, engine)


# ── dlt incremental prices (additional step) ─────────────────────────────────

def run_dlt_prices(full_refresh: str | None = None, batch_size: int = 50,
                   dry_run: bool = False) -> None:
    """Incremental dlt load on the stable universe: SPDR seeds + indices, FX rates,
    and the stocks and ETFs of dim_asset. Finviz picks change daily, so they stay out.
    `dry_run` logs the universe counts and loads nothing."""
    settings = PricesSettings(batch_size=batch_size)
    if full_refresh:
        run_prices([], settings=settings, full_refresh_ticker=full_refresh)
        return
    pipeline = make_pipeline(settings=settings)
    base = get_static_tickers() + INDICES
    if dry_run:
        assets = read_asset_tickers(pipeline)
        universe = select_universe(base, assets)
        s = summarize_universe(universe, base, assets, read_states(pipeline))
        logger.info("dlt universe (dry run): %d tickers — %d US base, %d FX, %d dim_asset; "
                    "%d new (5-year history), %d incremental",
                    s.total, s.base, s.fx, s.assets, s.new, s.known)
        return
    tickers = build_universe(base, pipeline)
    run_prices(tickers, pipeline=pipeline, settings=settings)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load raw market data into PostgreSQL.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dlt-prices", action="store_true",
                      help="run only the incremental dlt price load")
    mode.add_argument("--full-refresh", metavar="TICKER",
                      help="reload 5 years of dlt prices for one ticker")
    mode.add_argument("--fundamentals", action="store_true",
                      help="snapshot Yahoo fundamentals for dim_asset stocks and ETFs")
    mode.add_argument("--fundamentals-if-due", action="store_true",
                      help="same, but only when the last complete snapshot is 6+ days old")
    parser.add_argument("--dry-run", action="store_true",
                        help="with --dlt-prices: log the universe counts, load nothing")
    parser.add_argument("--batch-size", type=int, default=50)
    args = parser.parse_args(argv)
    if args.fundamentals or args.fundamentals_if_due:
        if args.fundamentals_if_due:
            last = last_complete_snapshot(read_snapshot_counts(make_fundamentals_pipeline()))
            if not fundamentals_due(last, _utc_now().date()):
                logger.info("fundamentals: last snapshot %s is recent, nothing to load", last)
                return 0
        run_fundamentals(settings=FundamentalsSettings(batch_size=args.batch_size))
    elif args.dlt_prices or args.full_refresh:
        run_dlt_prices(args.full_refresh, args.batch_size, args.dry_run)
    else:
        main()
    return 0


if __name__ == "__main__":
    sys.exit(cli())

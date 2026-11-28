"""Yahoo Finance OHLCV prices via yfinance (personal, non-commercial use only)."""
from __future__ import annotations

from datetime import date

import pandas as pd

# Global market indices — one per geographic zone (US, France, UK, Japan, India),
# downloaded exactly like equities.
INDICES = ["^GSPC", "^FCHI", "^FTSE", "^N225", "^BSESN"]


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

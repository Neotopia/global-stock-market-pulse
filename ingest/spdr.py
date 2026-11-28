"""SPDR sector ETF holdings (SSGA daily Excel) with a Wikipedia S&P 500 fallback.

Builds and reads seeds/tickers.csv, the stable US stock universe.
"""
from __future__ import annotations

import io
import logging
from pathlib import Path

import pandas as pd
import requests

logger = logging.getLogger(__name__)

SEEDS_PATH    = Path(__file__).parents[1] / "seeds" / "tickers.csv"
SEEDS_MAX_AGE = 30  # days before seeds/tickers.csv is considered stale

SECTOR_MAP = {
    "Information Technology": ("Technology",  "XLK"),
    "Financials":             ("Financial",   "XLF"),
    "Health Care":            ("Healthcare",  "XLV"),
    "Consumer Discretionary": ("Consumer",    "XLY"),
    "Energy":                 ("Energy",      "XLE"),
}

# Indices are fixed by design (they don't rotate), hence source = "manual".
INDEX_ROWS: list[dict] = [
    {"ticker": "^GSPC",  "name": "S&P 500",   "sector": "", "market": "US", "type": "index", "source": "manual", "etf": ""},
    {"ticker": "^FCHI",  "name": "CAC 40",     "sector": "", "market": "FR", "type": "index", "source": "manual", "etf": ""},
    {"ticker": "^FTSE",  "name": "FTSE 100",   "sector": "", "market": "UK", "type": "index", "source": "manual", "etf": ""},
    {"ticker": "^N225",  "name": "Nikkei 225", "sector": "", "market": "JP", "type": "index", "source": "manual", "etf": ""},
    {"ticker": "^BSESN", "name": "Sensex",     "sector": "", "market": "IN", "type": "index", "source": "manual", "etf": ""},
]


def parse_spdr_holdings(content: bytes, etf: str, label: str, n: int = 5) -> list[dict]:
    """Parse an SSGA holdings Excel file into the top n equity rows.

    File structure: 4 metadata rows, then column headers, then holdings sorted by weight desc.
    """
    df = pd.read_excel(io.BytesIO(content), skiprows=4, engine="openpyxl")
    df.columns = df.columns.str.strip()

    # Keep only equity rows: Ticker is a clean uppercase symbol (no "-", no empty)
    df = df.dropna(subset=["Ticker"])
    df = df[df["Ticker"].astype(str).str.match(r"^[A-Z]{1,5}$")]

    return [
        {
            "ticker": row["Ticker"],
            "name":   row.get("Name", ""),
            "sector": label,
            "market": "US",
            "type":   "stock",
            "source": "spdr",
            "etf":    etf,
        }
        for _, row in df.head(n).iterrows()
    ]


def fetch_spdr_holdings(etf: str, label: str, n: int = 5) -> list[dict]:
    """Download top n holdings of a SPDR ETF directly from SSGA's daily Excel file.

    SSGA publishes holdings as static Excel files (updated daily) — no JS rendering needed.
    URL pattern: holdings-daily-us-en-{etf_lowercase}.xlsx
    """
    url = (
        "https://www.ssga.com/library-content/products/fund-data/etfs/us/"
        f"holdings-daily-us-en-{etf.lower()}.xlsx"
    )
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
    r.raise_for_status()
    return parse_spdr_holdings(r.content, etf, label, n=n)


def shape_wikipedia_sp500(sp500: pd.DataFrame, sector_map: dict, n: int = 5) -> list[dict]:
    """Pick the first n components per GICS sector from the Wikipedia S&P 500 table."""
    rows: list[dict] = []
    for wiki_sector, (label, etf) in sector_map.items():
        for _, row in sp500[sp500["GICS Sector"] == wiki_sector].head(n).iterrows():
            rows.append({
                "ticker": row["Symbol"].replace(".", "-"),
                "name":   row["Security"],
                "sector": label,
                "market": "US",
                "type":   "stock",
                "source": "wikipedia_sp500",
                "etf":    etf,
            })
    return rows


def fetch_wikipedia_sp500(sector_map: dict, n: int = 5) -> list[dict]:
    """Fallback: scrape S&P 500 components from Wikipedia (alphabetical, not by weight)."""
    url   = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    sp500 = pd.read_html(url)[0]
    return shape_wikipedia_sp500(sp500, sector_map, n=n)


def build_seed_rows() -> list[dict]:
    """Index rows + top 5 holdings per SPDR sector ETF (SSGA first, Wikipedia fallback)."""
    stock_rows: list[dict] = []
    for wiki_sector, (label, etf) in SECTOR_MAP.items():
        try:
            holdings = fetch_spdr_holdings(etf, label, n=5)
            logger.info("  %s: %s", etf, [h["ticker"] for h in holdings])
            stock_rows.extend(holdings)
        except Exception as e:
            logger.warning("  %s SSGA failed (%s) — falling back to Wikipedia", etf, e)
            stock_rows.extend(fetch_wikipedia_sp500({wiki_sector: (label, etf)}, n=5))
    return INDEX_ROWS + stock_rows


def refresh_seeds_csv(path: Path = SEEDS_PATH) -> None:
    """Refresh seeds/tickers.csv with top 5 holdings per SPDR sector ETF.

    NOTE: 'source' column = how the ticker was selected (spdr / wikipedia_sp500 / manual),
    NOT where price data comes from. All prices — stocks AND indices — are downloaded
    from Yahoo Finance (see ingest.yahoo_prices).
    """
    rows = build_seed_rows()
    pd.DataFrame(rows).to_csv(path, index=False)
    logger.info("seeds/tickers.csv refreshed — %d entries", len(rows))


def get_static_tickers(path: Path = SEEDS_PATH) -> list[str]:
    """Read the stable stock universe from seeds/tickers.csv (25 US stocks, 5 per sector)."""
    df = pd.read_csv(path)
    return df[df["type"] == "stock"]["ticker"].tolist()

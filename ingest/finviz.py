"""Finviz screeners (volatile movers, analyst Strong Buys) and ticker news.

Requires: pip install finvizfinance
"""
from __future__ import annotations

import logging

import pandas as pd
from sqlalchemy.engine import Engine

from ingest.db import replace_table

logger = logging.getLogger(__name__)


def rank_volatile(frames: list[pd.DataFrame], n: int = 5) -> list[str]:
    """Dedup screener frames by ticker and keep the n largest absolute daily changes."""
    df = pd.concat(frames).drop_duplicates("Ticker")
    df["abs_change"] = df["Change"].str.replace("%", "", regex=False).astype(float).abs()
    return df.nlargest(n, "abs_change")["Ticker"].tolist()


def rank_by_volume(df: pd.DataFrame, n: int = 5) -> list[str]:
    """Parse volume (e.g. "3.21M" → 3210000) and keep the n most liquid tickers."""
    df = df.copy()
    df["vol_num"] = (
        df["Volume"]
        .str.replace("M", "e6", regex=False)
        .str.replace("K", "e3", regex=False)
        .astype(float)
    )
    return df.nlargest(n, "vol_num")["Ticker"].tolist()


def get_finviz_volatile(n: int = 5) -> list[str]:
    """Fetch the n most volatile stocks from the S&P 500 and NASDAQ 100 (abs daily change)."""
    try:
        from finvizfinance.screener.overview import Overview
        frames = []
        for index in ["S&P 500", "NASDAQ 100"]:
            screen = Overview()
            screen.set_filter(filters_dict={"Index": index})
            frames.append(screen.screener_view())

        tickers = rank_volatile(frames, n)
        logger.info("Finviz volatile (S&P 500 + NASDAQ 100): %s", tickers)
        return tickers
    except ImportError:
        logger.warning("finvizfinance not installed — run: pip install finvizfinance")
        return []
    except Exception as e:
        logger.warning("Finviz volatile unavailable (%s) — skipping", e)
        return []


def get_analyst_buys(n: int = 5) -> list[str]:
    """Fetch n S&P 500 stocks with a Strong Buy analyst consensus, most liquid first."""
    try:
        from finvizfinance.screener.overview import Overview
        screen = Overview()
        screen.set_filter(filters_dict={
            "Index":          "S&P 500",
            "Analyst Recom.": "Strong Buy (1)",
        })
        tickers = rank_by_volume(screen.screener_view(), n)
        logger.info("Finviz analyst buys: %s", tickers)
        return tickers
    except ImportError:
        logger.warning("finvizfinance not installed — run: pip install finvizfinance")
        return []
    except Exception as e:
        logger.warning("Finviz analyst buys unavailable (%s) — skipping", e)
        return []


def load_news_to_postgres(tickers: list[str], engine: Engine) -> None:
    """Fetch recent news for each ticker via Finviz and store a snapshot in ticker_news_raw."""
    try:
        from finvizfinance.ticker import finvizfinance as fvz
        all_news = []
        for ticker in tickers:
            try:
                news_df = fvz(ticker).ticker_news()
                news_df["ticker"] = ticker
                all_news.append(news_df)
            except Exception as e:
                logger.warning("No news for %s: %s", ticker, e)

        if not all_news:
            logger.warning("No news fetched — ticker_news_raw not updated")
            return

        df = pd.concat(all_news, ignore_index=True)
        replace_table(df, "ticker_news_raw", engine, cascade=False)
        logger.info("%d news articles loaded for %s", len(df), tickers)
    except ImportError:
        logger.warning("finvizfinance not installed — run: pip install finvizfinance")
    except Exception as e:
        logger.error("News load failed: %s", e)

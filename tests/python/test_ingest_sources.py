"""Unit tests for the ingest/ package — network and database are mocked."""
from __future__ import annotations

import io
import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from ingest import db, finviz, spdr, yahoo_prices


def _ssga_xlsx(tickers: list) -> bytes:
    buf = io.BytesIO()
    body = pd.DataFrame({"Name": [f"Co {t}" for t in tickers], "Ticker": tickers})
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        pd.DataFrame([["meta"]] * 4).to_excel(w, index=False, header=False)
        body.to_excel(w, index=False, startrow=4)
    return buf.getvalue()


def test_parse_spdr_keeps_clean_equity_tickers_in_order():
    content = _ssga_xlsx(["AAPL", "CASH_USD", None, "MSFT", "BRK-B", "NVDA", "AVGO", "ORCL", "CRM"])
    rows = spdr.parse_spdr_holdings(content, "XLK", "Technology", n=5)
    assert [r["ticker"] for r in rows] == ["AAPL", "MSFT", "NVDA", "AVGO", "ORCL"]
    assert rows[0] == {"ticker": "AAPL", "name": "Co AAPL", "sector": "Technology",
                       "market": "US", "type": "stock", "source": "spdr", "etf": "XLK"}


def test_shape_wikipedia_replaces_dots_and_limits_per_sector():
    sp500 = pd.DataFrame({
        "Symbol": ["BRK.B", "JPM", "XOM"],
        "Security": ["Berkshire", "JPMorgan", "Exxon"],
        "GICS Sector": ["Financials", "Financials", "Energy"],
    })
    rows = spdr.shape_wikipedia_sp500(sp500, {"Financials": ("Financial", "XLF")}, n=1)
    assert rows == [{"ticker": "BRK-B", "name": "Berkshire", "sector": "Financial", "market": "US",
                     "type": "stock", "source": "wikipedia_sp500", "etf": "XLF"}]


def test_build_seed_rows_falls_back_to_wikipedia_per_etf():
    def fake_spdr(etf, label, n=5):
        if etf == "XLE":
            raise RuntimeError("boom")
        return [{"ticker": etf + "1"}]

    with patch.object(spdr, "fetch_spdr_holdings", side_effect=fake_spdr), \
         patch.object(spdr, "fetch_wikipedia_sp500", return_value=[{"ticker": "WIKI"}]) as wiki:
        rows = spdr.build_seed_rows()
    wiki.assert_called_once_with({"Energy": ("Energy", "XLE")}, n=5)
    assert rows[:5] == spdr.INDEX_ROWS
    assert [r["ticker"] for r in rows[5:]] == ["XLK1", "XLF1", "XLV1", "XLY1", "WIKI"]


def test_refresh_and_read_seeds_roundtrip(tmp_path):
    path = tmp_path / "tickers.csv"
    stock = {"ticker": "AAPL", "name": "Apple", "sector": "Technology", "market": "US",
             "type": "stock", "source": "spdr", "etf": "XLK"}
    with patch.object(spdr, "build_seed_rows", return_value=spdr.INDEX_ROWS + [stock]):
        spdr.refresh_seeds_csv(path)
    assert list(pd.read_csv(path).columns) == ["ticker", "name", "sector", "market", "type", "source", "etf"]
    assert spdr.get_static_tickers(path) == ["AAPL"]


def test_seeds_path_points_to_repo_seeds():
    assert spdr.SEEDS_PATH.parent.name == "seeds"
    assert (spdr.SEEDS_PATH.parents[1] / "load_data.py").exists()


def test_rank_volatile_dedups_and_uses_absolute_change():
    a = pd.DataFrame({"Ticker": ["AAA", "BBB"], "Change": ["-9.00%", "1.00%"]})
    b = pd.DataFrame({"Ticker": ["AAA", "CCC"], "Change": ["-9.00%", "5.50%"]})
    assert finviz.rank_volatile([a, b], n=2) == ["AAA", "CCC"]


def test_rank_by_volume_parses_suffixes():
    df = pd.DataFrame({"Ticker": ["A", "B", "C"], "Volume": ["900K", "3.21M", "1.5M"]})
    assert finviz.rank_by_volume(df, n=2) == ["B", "C"]


def test_finviz_failure_returns_empty_list():
    with patch("finvizfinance.screener.overview.Overview", side_effect=RuntimeError("down")):
        assert finviz.get_finviz_volatile() == []
        assert finviz.get_analyst_buys() == []


def test_to_long_reshapes_wide_yfinance_frame():
    cols = pd.MultiIndex.from_product([["Close", "Volume"], ["AAPL", "^GSPC"]], names=["Price", "Ticker"])
    idx = pd.DatetimeIndex(["2026-01-02", "2026-01-05"], name="Date")
    wide = pd.DataFrame([[1.0, 2.0, 10, 20], [3.0, 4.0, 30, 40]], index=idx, columns=cols)
    long = yahoo_prices.to_long(wide)
    assert list(long.columns) == ["Date", "Ticker", "Close", "Volume"]
    assert len(long) == 4
    assert long.columns.name is None


def test_download_prices_calls_yfinance_with_same_arguments():
    fake_yf = MagicMock()
    dl = fake_yf.download
    with patch.dict(sys.modules, {"yfinance": fake_yf}), \
         patch.object(yahoo_prices, "to_long", return_value="ok"):
        assert yahoo_prices.download_prices(["A", "B"], "s", "e") == "ok"
    dl.assert_called_once_with("A B", start="s", end="e", threads=False, auto_adjust=True)


def test_make_engine_forces_psycopg2():
    engine = db.make_engine("postgresql://u:p@localhost/x")
    assert engine.url.drivername == "postgresql+psycopg2"


@pytest.mark.parametrize("cascade, sql", [(True, "DROP TABLE IF EXISTS t CASCADE"),
                                          (False, "DROP TABLE IF EXISTS t")])
def test_replace_table_drops_then_writes(cascade, sql):
    engine = MagicMock()
    df = MagicMock()
    db.replace_table(df, "t", engine, cascade=cascade)
    conn = engine.begin.return_value.__enter__.return_value
    assert str(conn.execute.call_args.args[0]) == sql
    df.to_sql.assert_called_once_with("t", engine, if_exists="replace", index=False)

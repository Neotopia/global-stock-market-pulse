"""load_data.py stays a drop-in orchestrator: same public names, same flow."""
from __future__ import annotations

import inspect
from unittest.mock import MagicMock, patch

import pytest

import load_data

PUBLIC = ["INDICES", "SEEDS_MAX_AGE", "SEEDS_PATH", "download_prices", "get_analyst_buys",
          "get_finviz_volatile", "get_static_tickers", "load_news_to_postgres",
          "load_to_postgres", "main", "refresh_seeds_csv"]


@pytest.mark.parametrize("name", PUBLIC)
def test_public_names_still_importable(name):
    assert hasattr(load_data, name)


def test_signatures_unchanged():
    sig = lambda f: str(inspect.signature(f))  # noqa: E731
    assert sig(load_data.download_prices) == "(tickers: 'list[str]', start: 'date', end: 'date') -> 'pd.DataFrame'"
    assert sig(load_data.load_to_postgres) == "(df: 'pd.DataFrame', engine: 'Engine') -> 'None'"
    assert sig(load_data.load_news_to_postgres) == "(tickers: 'list[str]', engine: 'Engine') -> 'None'"
    assert sig(load_data.get_finviz_volatile) == "(n: 'int' = 5) -> 'list[str]'"
    assert sig(load_data.get_analyst_buys) == "(n: 'int' = 5) -> 'list[str]'"
    assert sig(load_data.main) == "() -> 'None'"
    assert load_data.INDICES == ["^GSPC", "^FCHI", "^FTSE", "^N225", "^BSESN"]
    assert load_data.SEEDS_MAX_AGE == 30


def test_assemble_tickers_dedups_and_adds_indices():
    out = load_data.assemble_tickers(["AAPL", "MSFT"], ["AAPL", "TSLA"], ["MSFT"])
    assert sorted(out) == sorted({"AAPL", "MSFT", "TSLA", *load_data.INDICES})


def _run_main(volatile, download_side_effect=None):
    m = MagicMock()
    m.download_prices.side_effect = download_side_effect
    with patch.multiple(load_data, make_engine=m.make_engine, refresh_seeds_csv=m.refresh,
                        get_static_tickers=MagicMock(return_value=["AAPL"]),
                        get_finviz_volatile=MagicMock(return_value=volatile),
                        get_analyst_buys=MagicMock(return_value=["NVDA"]),
                        download_prices=m.download_prices, load_to_postgres=m.load,
                        load_news_to_postgres=m.news):
        load_data.main()
    return m


def test_main_flow_downloads_loads_and_fetches_news():
    m = _run_main(["TSLA"])
    tickers = m.download_prices.call_args.args[0]
    assert sorted(tickers) == sorted({"AAPL", "TSLA", "NVDA", *load_data.INDICES})
    m.load.assert_called_once_with(m.download_prices.return_value, m.make_engine.return_value)
    m.news.assert_called_once_with(["TSLA"], m.make_engine.return_value)


def test_main_skips_news_without_volatile_and_stops_on_download_error():
    assert not _run_main([]).news.called
    with pytest.raises(RuntimeError, match="yahoo down"):
        _run_main(["TSLA"], download_side_effect=RuntimeError("yahoo down"))

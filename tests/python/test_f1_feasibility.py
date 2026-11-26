"""Unit tests for F1. yfinance is never imported: every fetcher is fake."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "feasibility"))

import f1_yfinance_feasibility as f1  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "f1_tickers_fictional.txt"


class FakeClock:
    """Deterministic clock; sleeping advances time."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class YFRateLimitError(Exception):
    """Same class name as yfinance's rate-limit exception."""


def test_read_tickers_plain_list_skips_comments_blanks_and_duplicates():
    assert f1.read_tickers(FIXTURE) == ["AAA.PA", "BBB.DE", "CCC.AS", "DDD.MI", "EEE.L"]


def test_read_tickers_csv_with_ticker_column(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("name,Ticker\nA,AAA.PA\nB,\nC,BBB.DE\n", encoding="utf-8")
    assert f1.read_tickers(path) == ["AAA.PA", "BBB.DE"]


@pytest.mark.parametrize("n,size,expected", [(0, 50, []), (5, 2, [2, 2, 1]), (650, 50, [50] * 13)])
def test_batches_sizes(n, size, expected):
    items = [f"T{i}" for i in range(n)]
    result = list(f1.batches(items, size))
    assert [len(b) for b in result] == expected
    assert [t for b in result for t in b] == items


def test_batches_rejects_zero_size():
    with pytest.raises(ValueError):
        list(f1.batches(["A"], 0))


def test_rate_limiter_spaces_requests():
    clock = FakeClock()
    limiter = f1.RateLimiter(60, clock=clock, sleep=clock.sleep)
    for _ in range(4):
        limiter.acquire()
    assert clock.now == pytest.approx(3.0)
    assert limiter.total_wait == pytest.approx(3.0)


def test_rate_limiter_no_wait_when_requests_are_slow():
    clock = FakeClock()
    limiter = f1.RateLimiter(60, clock=clock, sleep=clock.sleep)
    limiter.acquire()
    clock.now += 5
    limiter.acquire()
    assert clock.sleeps == []


def test_rate_limiter_rejects_non_positive_rate():
    with pytest.raises(ValueError):
        f1.RateLimiter(0)


@pytest.mark.parametrize(
    "exc,category",
    [
        (YFRateLimitError("Too Many Requests. Rate limited. Try after a while."), f1.RATE_LIMIT),
        (Exception("HTTP Error 429"), f1.RATE_LIMIT),
        (TimeoutError("read"), f1.NETWORK),
        (ConnectionError("reset"), f1.NETWORK),
        (Exception("curl: (28) Operation timed out"), f1.NETWORK),
        (Exception("$XXX.PA: possibly delisted; no timezone found"), f1.NOT_FOUND),
        (Exception("HTTP Error 404: Not Found"), f1.NOT_FOUND),
        (KeyError("chart"), f1.OTHER),
    ],
)
def test_classify_error(exc, category):
    assert f1.classify_error(exc) == category


def test_run_aggregates_outcomes_and_never_keeps_data():
    outcomes = {
        "AAA.PA": 1250,
        "BBB.DE": 0,
        "CCC.AS": YFRateLimitError("Too Many Requests"),
        "DDD.MI": Exception("possibly delisted"),
        "EEE.L": 1250,
    }

    def fetch(ticker):
        value = outcomes[ticker]
        if isinstance(value, Exception):
            raise value
        return value

    clock = FakeClock()
    summary = f1.run(
        list(outcomes), fetch, batch_size=2, requests_per_minute=60,
        batch_pause=5, clock=clock, sleep=clock.sleep,
    )
    d = summary.as_dict()
    assert d["tickers"] == 5
    assert d["batches"] == 3
    assert d["categories"] == {
        "ok": 2, "empty": 1, "rate_limit": 1, "not_found": 1, "network": 0, "other": 0,
    }
    assert d["failures"] == 3
    assert d["failure_rate"] == 0.6
    assert d["first_rate_limit_at_request"] == 3
    assert d["rows_total"] == 2500
    # 4 limiter gaps of 1 s, partly covered by 2 batch pauses of 5 s.
    assert clock.sleeps.count(5) == 2
    assert d["duration_seconds"] == pytest.approx(12.0)
    assert set(d) >= {"duration_seconds", "batch_duration_seconds", "rate_limiter_wait_seconds"}


def test_markdown_summary_has_counts_only():
    summary = f1.run(["AAA.PA"], lambda t: 3, clock=FakeClock(), sleep=lambda s: None)
    text = f1.format_markdown(summary)
    assert "| Tickers | 1 |" in text
    assert "| ok | 1 |" in text
    assert "AAA.PA" not in text


def test_main_writes_summaries_without_tickers(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(f1.time, "sleep", lambda s: None)
    md = tmp_path / "summary.md"
    js = tmp_path / "summary.json"
    code = f1.main(
        [str(FIXTURE), "--batch-size", "2", "--requests-per-minute", "6000",
         "--batch-pause", "0", "--summary-file", str(md), "--json-file", str(js)],
        fetch=lambda t: 10,
    )
    assert code == 0
    out = capsys.readouterr().out
    assert json.loads(out)["categories"]["ok"] == 5
    assert json.loads(js.read_text())["tickers"] == 5
    for text in (out, md.read_text()):
        assert "AAA.PA" not in text


def test_main_empty_file_returns_error(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("# nothing\n", encoding="utf-8")
    assert f1.main([str(path)], fetch=lambda t: 1) == 2


def test_yfinance_is_not_imported():
    assert "yfinance" not in sys.modules

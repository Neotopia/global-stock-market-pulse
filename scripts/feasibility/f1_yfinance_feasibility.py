"""Feasibility test F1: can a GitHub Actions runner download ~650 European
tickers from yfinance?

Downloads the price history of every ticker in an input file, in batches,
under a client-side request cap, and prints an aggregate summary: counts,
timings and error categories. It never prints or writes prices, rows or
per-ticker values, because the repository and its CI logs are public.

Usage:
    python scripts/feasibility/f1_yfinance_feasibility.py TICKERS_FILE \
        [--batch-size 50] [--requests-per-minute 60] [--period 5y] \
        [--batch-pause 5] [--summary-file PATH]

The tickers file holds one Yahoo symbol per line; blank lines and lines
starting with '#' are ignored. A CSV with a 'ticker' column also works.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence

# Error categories reported in the summary.
OK = "ok"
EMPTY = "empty"
RATE_LIMIT = "rate_limit"
NOT_FOUND = "not_found"
NETWORK = "network"
OTHER = "other"
CATEGORIES = (OK, EMPTY, RATE_LIMIT, NOT_FOUND, NETWORK, OTHER)

# A fetcher downloads one ticker and returns the number of rows received.
Fetcher = Callable[[str], int]


def read_tickers(path: Path) -> list[str]:
    """Read tickers from a plain list or a CSV with a 'ticker' column,
    dropping blanks, comments and duplicates while keeping order."""
    text = path.read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines()]
    first = next((line for line in lines if line and not line.startswith("#")), "")
    if "," in first and "ticker" in first.lower().split(","):
        rows = csv.DictReader(line for line in lines if not line.startswith("#"))
        key = next(k for k in rows.fieldnames or [] if k.lower() == "ticker")
        raw = [(row.get(key) or "").strip() for row in rows]
    else:
        raw = [line for line in lines if not line.startswith("#")]
    seen: set[str] = set()
    tickers = []
    for ticker in raw:
        if ticker and ticker not in seen:
            seen.add(ticker)
            tickers.append(ticker)
    return tickers


def batches(items: Sequence[str], size: int) -> Iterator[list[str]]:
    """Split items into consecutive batches of at most `size`."""
    if size < 1:
        raise ValueError("batch size must be at least 1")
    for start in range(0, len(items), size):
        yield list(items[start : start + size])


class RateLimiter:
    """Spaces requests so that at most `per_minute` start in any minute."""

    def __init__(
        self,
        per_minute: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if per_minute <= 0:
            raise ValueError("requests per minute must be positive")
        self.interval = 60.0 / per_minute
        self._clock = clock
        self._sleep = sleep
        self._next_allowed: float | None = None
        self.total_wait = 0.0

    def acquire(self) -> None:
        now = self._clock()
        if self._next_allowed is not None and now < self._next_allowed:
            wait = self._next_allowed - now
            self._sleep(wait)
            self.total_wait += wait
            now = self._next_allowed
        self._next_allowed = now + self.interval


def classify_error(exc: BaseException) -> str:
    """Map an exception raised by yfinance to a summary category."""
    name = type(exc).__name__.lower()
    message = str(exc).lower()
    text = f"{name} {message}"
    if "ratelimit" in name or "too many requests" in text or "429" in message or "rate limit" in text:
        return RATE_LIMIT
    if isinstance(exc, (TimeoutError, ConnectionError)) or any(
        word in text for word in ("timeout", "timed out", "connection", "ssl", "curl")
    ):
        return NETWORK
    if any(
        word in text
        for word in ("not found", "404", "delisted", "no data found", "no timezone", "symbol may be")
    ):
        return NOT_FOUND
    return OTHER


@dataclass
class BatchResult:
    size: int
    duration: float
    categories: Counter = field(default_factory=Counter)


@dataclass
class RunSummary:
    tickers: int = 0
    batch_size: int = 0
    requests_per_minute: float = 0.0
    duration: float = 0.0
    rate_limiter_wait: float = 0.0
    categories: Counter = field(default_factory=Counter)
    batch_durations: list[float] = field(default_factory=list)
    rows_total: int = 0
    first_rate_limit_at: int | None = None

    @property
    def failures(self) -> int:
        return self.tickers - self.categories[OK]

    @property
    def failure_rate(self) -> float:
        return self.failures / self.tickers if self.tickers else 0.0

    def as_dict(self) -> dict:
        durations = self.batch_durations
        return {
            "tickers": self.tickers,
            "batches": len(durations),
            "batch_size": self.batch_size,
            "requests_per_minute": self.requests_per_minute,
            "duration_seconds": round(self.duration, 1),
            "rate_limiter_wait_seconds": round(self.rate_limiter_wait, 1),
            "batch_duration_seconds": {
                "min": round(min(durations), 1) if durations else 0.0,
                "mean": round(sum(durations) / len(durations), 1) if durations else 0.0,
                "max": round(max(durations), 1) if durations else 0.0,
            },
            "failures": self.failures,
            "failure_rate": round(self.failure_rate, 4),
            "categories": {cat: self.categories[cat] for cat in CATEGORIES},
            "rows_total": self.rows_total,
            "first_rate_limit_at_request": self.first_rate_limit_at,
        }


def run(
    tickers: Sequence[str],
    fetch: Fetcher,
    batch_size: int = 50,
    requests_per_minute: float = 60.0,
    batch_pause: float = 5.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> RunSummary:
    """Download every ticker and aggregate outcomes. Only counts and
    timings are kept; the fetcher's data never leaves it."""
    limiter = RateLimiter(requests_per_minute, clock=clock, sleep=sleep)
    summary = RunSummary(
        tickers=len(tickers), batch_size=batch_size, requests_per_minute=requests_per_minute
    )
    start = clock()
    request_index = 0
    for index, batch in enumerate(batches(tickers, batch_size)):
        if index > 0 and batch_pause > 0:
            sleep(batch_pause)
        batch_start = clock()
        for ticker in batch:
            limiter.acquire()
            request_index += 1
            try:
                rows = int(fetch(ticker))
                category = OK if rows > 0 else EMPTY
                summary.rows_total += max(rows, 0)
            except Exception as exc:  # noqa: BLE001 - every failure is a measurement
                category = classify_error(exc)
            if category == RATE_LIMIT and summary.first_rate_limit_at is None:
                summary.first_rate_limit_at = request_index
            summary.categories[category] += 1
        summary.batch_durations.append(clock() - batch_start)
    summary.duration = clock() - start
    summary.rate_limiter_wait = limiter.total_wait
    return summary


def format_markdown(summary: RunSummary) -> str:
    """Render the aggregate summary as Markdown for the job summary."""
    d = summary.as_dict()
    lines = [
        "## F1 — yfinance feasibility",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| Tickers | {d['tickers']} |",
        f"| Batches (size) | {d['batches']} ({d['batch_size']}) |",
        f"| Request cap | {d['requests_per_minute']:g} / min |",
        f"| Total duration | {d['duration_seconds']} s |",
        f"| Rate-limiter wait | {d['rate_limiter_wait_seconds']} s |",
        "| Batch duration min / mean / max | "
        f"{d['batch_duration_seconds']['min']} / {d['batch_duration_seconds']['mean']} / "
        f"{d['batch_duration_seconds']['max']} s |",
        f"| Failures | {d['failures']} ({d['failure_rate']:.1%}) |",
        f"| First rate-limit error at request | {d['first_rate_limit_at_request'] or '—'} |",
        "",
        "| Category | Tickers |",
        "|---|---|",
    ]
    lines += [f"| {cat} | {count} |" for cat, count in d["categories"].items()]
    return "\n".join(lines) + "\n"


def yfinance_fetcher(period: str) -> Fetcher:
    """Real fetcher: one yfinance history request per ticker. Imported
    lazily so tests never load yfinance."""
    import yfinance as yf

    def fetch(ticker: str) -> int:
        frame = yf.Ticker(ticker).history(period=period, auto_adjust=False, raise_errors=True)
        return len(frame)

    return fetch


def parse_args(argv: Iterable[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tickers_file", type=Path)
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--requests-per-minute", type=float, default=60.0)
    parser.add_argument("--batch-pause", type=float, default=5.0, help="seconds between batches")
    parser.add_argument("--period", default="5y", help="yfinance history period")
    parser.add_argument("--summary-file", type=Path, help="append Markdown summary here")
    parser.add_argument("--json-file", type=Path, help="write the JSON summary here")
    return parser.parse_args(list(argv) if argv is not None else None)


def main(argv: Iterable[str] | None = None, fetch: Fetcher | None = None) -> int:
    args = parse_args(argv)
    tickers = read_tickers(args.tickers_file)
    if not tickers:
        print("No tickers in input file.", file=sys.stderr)
        return 2
    summary = run(
        tickers,
        fetch or yfinance_fetcher(args.period),
        batch_size=args.batch_size,
        requests_per_minute=args.requests_per_minute,
        batch_pause=args.batch_pause,
    )
    print(json.dumps(summary.as_dict(), indent=2))
    if args.summary_file:
        with args.summary_file.open("a", encoding="utf-8") as handle:
            handle.write(format_markdown(summary))
    if args.json_file:
        args.json_file.write_text(json.dumps(summary.as_dict(), indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

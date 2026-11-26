"""Feasibility test F3: Stooq CSV download (key requirement, quota, terms).

Gate G3 (Stooq terms of use) must be cleared before this script is run
against the real endpoint. Unit tests mock every HTTP call.

The report holds only metadata: ticker, Stooq symbol, HTTP status,
classification and row count. Price values are never printed.

Usage (only once G3 is cleared):
    STOOQ_API_KEY=... python -m scripts.feasibility.f3_stooq AAPL MC.PA 7203.T
The key is optional, read from the environment and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from urllib.parse import urlencode

BASE_URL = "https://stooq.com/q/d/l/"
API_KEY_ENV = "STOOQ_API_KEY"  # pragma: allowlist secret (env var name)
DEFAULT_TICKERS = ("AAPL", "MC.PA", "SAP.DE", "HSBA.L", "7203.T")
TIMEOUT_SECONDS = 20

# yfinance suffix -> Stooq suffix. Unverified for non-US markets until the
# real run; a ticker classified "not_found" points at a wrong mapping.
SUFFIX_MAP = {
    "": "us",
    "PA": "fr",
    "DE": "de",
    "F": "de",
    "L": "uk",
    "T": "jp",
    "HK": "hk",
    "AS": "nl",
    "MI": "it",
    "MC": "es",
    "SW": "ch",
    "TO": "ca",
}

OK = "ok"
KEY_REQUIRED = "key_required"
QUOTA_EXCEEDED = "quota_exceeded"
NOT_FOUND = "not_found"
UNEXPECTED = "unexpected"

_KEY_MARKERS = ("apikey", "api key", "api_key")
_QUOTA_MARKERS = ("exceeded the daily hits limit", "limit", "quota")
_NOT_FOUND_MARKERS = ("no data", "brak danych")


def to_stooq_symbol(ticker: str) -> str:
    """Map a yfinance ticker to a Stooq symbol, e.g. MC.PA -> mc.fr."""
    ticker = ticker.strip()
    if not ticker:
        raise ValueError("empty ticker")
    base, _, suffix = ticker.rpartition(".") if "." in ticker else (ticker, "", "")
    suffix = suffix.upper()
    if suffix not in SUFFIX_MAP:
        raise ValueError(f"unsupported market suffix: .{suffix}")
    # US class shares such as BRK-B are written BRK-B.US on Stooq.
    return f"{base.lower()}.{SUFFIX_MAP[suffix]}"


def build_url(symbol: str, api_key: str | None = None) -> str:
    params = {"s": symbol, "i": "d"}
    if api_key:
        params["apikey"] = api_key
    return f"{BASE_URL}?{urlencode(params)}"


def redact(url: str) -> str:
    """Drop the key from a URL before it is logged."""
    if "apikey=" not in url:
        return url
    head, _, tail = url.partition("apikey=")
    _, amp, rest = tail.partition("&")
    return f"{head}apikey=REDACTED{amp}{rest}"


def count_rows(body: str) -> int:
    lines = [line for line in body.strip().splitlines() if line.strip()]
    return max(len(lines) - 1, 0)


def classify(status: int, body: str) -> str:
    text = body.strip().lower()
    if status == 200 and text.startswith("date,") and count_rows(body) > 0:
        return OK
    if status in (401, 403) or any(m in text for m in _KEY_MARKERS):
        return KEY_REQUIRED
    if status == 429 or any(m in text for m in _QUOTA_MARKERS):
        return QUOTA_EXCEEDED
    if status == 404 or any(m in text for m in _NOT_FOUND_MARKERS):
        return NOT_FOUND
    if status == 200 and text.startswith("date,"):
        return NOT_FOUND
    return UNEXPECTED


@dataclass
class Result:
    ticker: str
    symbol: str
    http_status: int | None
    classification: str
    row_count: int
    message: str  # short, non-price hint for non-ok answers


def _hint(classification: str, body: str) -> str:
    if classification == OK:
        return ""
    # First line only, truncated: error pages are text, not prices.
    first = body.strip().splitlines()[0] if body.strip() else ""
    return first[:120]


def probe(ticker: str, api_key: str | None, session) -> Result:
    symbol = to_stooq_symbol(ticker)
    try:
        resp = session.get(build_url(symbol, api_key), timeout=TIMEOUT_SECONDS)
    except Exception as exc:  # noqa: BLE001 - report, never crash the run
        return Result(ticker, symbol, None, UNEXPECTED, 0, type(exc).__name__)
    body = resp.text or ""
    cls = classify(resp.status_code, body)
    rows = count_rows(body) if cls == OK else 0
    hint = _hint(cls, body)
    if api_key:
        hint = hint.replace(api_key, "REDACTED")
    return Result(ticker, symbol, resp.status_code, cls, rows, hint)


def run(tickers, session=None, env=None) -> list[Result]:
    env = os.environ if env is None else env
    api_key = env.get(API_KEY_ENV) or None
    if session is None:
        import requests

        session = requests.Session()
    return [probe(t, api_key, session) for t in tickers]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tickers", nargs="*", default=list(DEFAULT_TICKERS))
    args = parser.parse_args(argv)
    key_set = bool(os.environ.get(API_KEY_ENV))
    results = run(args.tickers)
    print(json.dumps({"api_key_set": key_set,
                      "results": [asdict(r) for r in results]}, indent=2))
    return 0 if all(r.classification == OK for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())

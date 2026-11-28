"""Pure sanity checks for seeds/etf_pea.csv: ISIN checksum and Yahoo suffix vs currency."""
from __future__ import annotations

import csv
import sys
from pathlib import Path

SEED = Path(__file__).resolve().parents[2] / "seeds" / "etf_pea.csv"
SUFFIX_CURRENCY = {".PA": "EUR", ".DE": "EUR", ".AS": "EUR", ".MI": "EUR", ".L": "GBP"}


def isin_is_valid(isin: str) -> bool:
    """Check ISIN format and its Luhn check digit (letters expand to 10..35)."""
    if len(isin) != 12 or not isin[:2].isalpha() or not isin[-1].isdigit() or not isin.isalnum():
        return False
    digits = "".join(str(int(c, 36)) for c in isin.upper())
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            n = n - 9 if n > 9 else n
        total += n
    return total % 10 == 0


def suffix_matches_currency(ticker: str, currency: str) -> bool:
    """True when the Yahoo exchange suffix is known and trades in the given currency."""
    suffix = "." + ticker.rsplit(".", 1)[-1] if "." in ticker else ""
    return SUFFIX_CURRENCY.get(suffix) == currency


def validate_rows(rows: list[dict[str, str]]) -> list[str]:
    errors = []
    for row in rows:
        if not isin_is_valid(row["isin"]):
            errors.append(f"{row['ticker']}: invalid ISIN {row['isin']}")
        if not suffix_matches_currency(row["ticker"], row["currency"]):
            errors.append(f"{row['ticker']}: suffix does not match currency {row['currency']}")
    return errors


def load_rows(path: Path = SEED) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


if __name__ == "__main__":
    problems = validate_rows(load_rows())
    print("\n".join(problems) or "etf_pea seed OK")
    sys.exit(1 if problems else 0)

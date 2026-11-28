"""Tests for the PEA ETF seed validator and for the committed seed itself."""
from scripts.etf.validate_etf_seed import (
    isin_is_valid,
    load_rows,
    suffix_matches_currency,
    validate_rows,
)

EXPECTED_COLUMNS = [
    "ticker", "isin", "name", "benchmark", "expense_ratio", "distribution",
    "replication", "issuer", "currency", "checked_on", "source_url", "pea_eligible_claimed",
]


def test_isin_checksum_accepts_known_isins():
    assert isin_is_valid("LU1681043599")
    assert isin_is_valid("US0378331005")


def test_isin_checksum_rejects_bad_digit_and_format():
    assert not isin_is_valid("LU1681043598")
    assert not isin_is_valid("LU16810435")
    assert not isin_is_valid("1U1681043599")


def test_suffix_currency():
    assert suffix_matches_currency("CW8.PA", "EUR")
    assert not suffix_matches_currency("CW8.PA", "USD")
    assert not suffix_matches_currency("CW8", "EUR")


def test_committed_seed_is_valid():
    rows = load_rows()
    assert 15 <= len(rows) <= 30
    assert list(rows[0].keys()) == EXPECTED_COLUMNS
    assert validate_rows(rows) == []

"""ISIN → yfinance ticker mapping (spec S5): pure rules only, fictional companies, no network."""
from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from ingest import mapping as m
from ingest.stoxx600 import isin_checksum_ok

AS_OF = date(2026, 11, 26)


def isin(body: str) -> str:
    """Fictional ISIN with a valid check digit appended to an 11-character body."""
    for digit in "0123456789":
        if isin_checksum_ok(body + digit):
            return body + digit
    raise AssertionError(body)


FR_ACME = isin("FR000ACME00")
DK_NORD = isin("DK00NORD000")
DE_BAYW = isin("DE000BAYW00")
US_ACME = isin("US000ACME00")
GB_FILE = isin("GB000FILE00")
NL_OVER = isin("NL000OVER00")


@pytest.fixture
def fd():
    frame = pd.DataFrame(
        {"name": ["Acme Industries S.A.", "Nordlys A/S", "Bayerische Werkzeug AG",
                  "Acme Industries ADR", "Mismatch Holdings plc", "Broken Isin SA"],
         "isin": [FR_ACME, DK_NORD, DE_BAYW, US_ACME, isin("GB000MISM00"), "FR0000000000"],
         "country": ["France", "Denmark", "Germany", "France", "United Kingdom", "France"]},
        index=["ACME.PA", "NORD-B.CO", "BWZ.DE", "ACMEY", "ZZZ.PA", "BRK.PA"])
    return m.FdIndex.from_frame(frame)


def row(ticker, name, exchange, country, file_isin=None):
    return {"as_of_date": AS_OF, "ticker": ticker, "name": name, "exchange": exchange,
            "country": country, "isin": file_isin}


# ── Labels, MIC and suffixes ─────────────────────────────────────────────────

@pytest.mark.parametrize("label, mic", [
    ("Nyse Euronext - Euronext Paris", "XPAR"),
    ("Xetra", "XETR"),
    ("Deutsche Boerse Xetra", "XETR"),
    ("  euronext   AMSTERDAM ", "XAMS"),
    ("Nasdaq Omx Nordic", "XSTO"),
    ("Omx Nordic Exchange Copenhagen A/S", "XCSE"),
    ("London Stock Exchange", "XLON"),
    ("SIX Swiss Exchange", "XSWX"),
    ("Athens Exchange S.A. Cash Market", "XATH"),
    ("Moon Exchange", None),
    ("", None),
    (None, None),
])
def test_exchange_to_mic(label, mic):
    assert m.exchange_to_mic(label) == mic


def test_every_known_mic_has_a_suffix():
    assert set(m.EXCHANGE_MIC.values()) <= set(m.MIC_SUFFIX)
    assert len(set(m.MIC_SUFFIX.values())) == len(m.MIC_SUFFIX)


@pytest.mark.parametrize("ticker, mic, expected", [
    ("NOVO B", "XCSE", "NOVO-B.CO"),
    ("BT.A", "XLON", "BT-A.L"),
    ("NDA FI", "XHEL", "NDA-FI.HE"),
    ("air", "XPAR", "AIR.PA"),
    ("  SAP ", "XETR", "SAP.DE"),
    ("ABC", "XNYS", None),
    ("ABC", None, None),
    ("", "XPAR", None),
])
def test_yf_symbol(ticker, mic, expected):
    assert m.yf_symbol(ticker, mic) == expected


# ── Names ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("a, b, at_least", [
    ("ACME INDUSTRIES SA", "Acme Industries S.A.", 1.0),
    ("NORDLYS CLASS B", "Nordlys A/S", 1.0),
    ("SOCIETE GENERALE DES EAUX", "Société Générale des Eaux SA", 1.0),
    ("KONINKLIJKE ZUIVEL", "Koninklijke Zuivel N.V.", 1.0),
])
def test_name_similarity_ignores_legal_noise(a, b, at_least):
    assert m.name_similarity(a, b) >= at_least


def test_name_similarity_low_for_different_companies():
    assert m.name_similarity("ACME INDUSTRIES", "Zephyr Shipping Ltd") < 0.5
    assert m.name_similarity("", "Acme") == 0.0
    assert m.name_similarity(None, None) == 0.0


def test_strict_similarity_rejects_a_single_shared_word():
    assert m.name_similarity("ACME SUBSCRIPTION RIGHTS", "Acme Oyj") >= 0.9
    assert m.strict_similarity("ACME SUBSCRIPTION RIGHTS", "Acme Oyj") < m.NAME_COUNTRY_MIN


def test_symbol_hit_trusted():
    assert m.symbol_hit_trusted(0.9, US_ACME, "France")          # names agree
    assert m.symbol_hit_trusted(0.1, DE_BAYW, "Germany")         # abbreviation, same country
    assert not m.symbol_hit_trusted(0.1, US_ACME, "France")      # reused ticker elsewhere
    assert not m.symbol_hit_trusted(1.0, None, "France")


# ── Overrides ────────────────────────────────────────────────────────────────

def test_read_overrides(tmp_path):
    path = tmp_path / "o.csv"
    path.write_text("source_ticker,mic,yf_ticker,isin,note\n"
                    f"OVR,xams,OVR-A.AS,{NL_OVER},share class\n"
                    "ONLYT,XPAR,ONLY.PA,,ticker only\n")
    ov = m.read_overrides(path)
    assert ov[("OVR", "XAMS")].yf_ticker == "OVR-A.AS"
    assert ov[("OVR", "XAMS")].isin == NL_OVER
    assert ov[("ONLYT", "XPAR")].isin is None
    assert m.read_overrides(tmp_path / "missing.csv") == {}


def test_read_overrides_rejects_bad_isin(tmp_path):
    path = tmp_path / "o.csv"
    path.write_text("source_ticker,mic,yf_ticker,isin,note\nX,XPAR,X.PA,FR0000000001,bad\n")
    with pytest.raises(ValueError, match="invalid ISIN"):
        m.read_overrides(path)


def test_repo_overrides_seed_is_valid():
    ov = m.read_overrides()
    assert all(k[1] in m.MIC_SUFFIX for k in ov)


# ── match_row precedence ─────────────────────────────────────────────────────

def test_symbol_match(fd):
    r = m.match_row(row("ACME", "ACME INDUSTRIES SA", "Nyse Euronext - Euronext Paris", "France"),
                    fd, {})
    assert (r.yf_ticker, r.isin, r.isin_source, r.match_method) == (
        "ACME.PA", FR_ACME, "financedatabase", "symbol")
    assert r.isin_country == "FR"
    assert r.reference_name == "Acme Industries S.A."


def test_share_class_with_space(fd):
    r = m.match_row(row("NORD B", "NORDLYS CLASS B", "Omx Nordic Exchange Copenhagen A/S",
                        "Denmark"), fd, {})
    assert (r.yf_ticker, r.isin, r.match_method) == ("NORD-B.CO", DK_NORD, "symbol")


def test_abbreviated_name_kept_on_country(fd):
    r = m.match_row(row("BWZ", "BWZ", "Xetra", "Germany"), fd, {})
    assert r.isin == DE_BAYW and r.match_method == "symbol"


def test_untrusted_symbol_hit_falls_back_to_name_country(fd):
    # ZZZ.PA exists but is another company in another country: not trusted, and no
    # name+country candidate either → unmatched.
    r = m.match_row(row("ZZZ", "ZEPHYR ROBOTICS", "Nyse Euronext - Euronext Paris", "France"),
                    fd, {})
    assert r.isin is None and r.match_method == "unmatched"


def test_name_country_fallback_skips_us_adr(fd):
    r = m.match_row(row("ACM", "ACME INDUSTRIES", "Nyse Euronext - Euronext Paris", "France"),
                    fd, {})
    assert (r.yf_ticker, r.isin, r.match_method) == ("ACM.PA", FR_ACME, "name_country")


def test_file_isin_wins_over_financedatabase(fd):
    r = m.match_row(row("ACME", "ACME INDUSTRIES SA", "Nyse Euronext - Euronext Paris", "France",
                        file_isin=GB_FILE), fd, {})
    assert (r.isin, r.isin_source, r.match_method) == (GB_FILE, "file", "symbol")


def test_invalid_file_isin_is_ignored(fd):
    r = m.match_row(row("ACME", "ACME INDUSTRIES SA", "Nyse Euronext - Euronext Paris", "France",
                        file_isin="FR0000000001"), fd, {})
    assert r.isin_source == "financedatabase"


def test_override_wins_over_file_and_rule(fd):
    ov = {("ACME", "XPAR"): m.Override("ACME", "XPAR", "ACME-B.PA", NL_OVER, "")}
    r = m.match_row(row("ACME", "ACME INDUSTRIES SA", "Nyse Euronext - Euronext Paris", "France",
                        file_isin=GB_FILE), fd, ov)
    assert (r.yf_ticker, r.isin, r.isin_source, r.match_method) == (
        "ACME-B.PA", NL_OVER, "override", "override")


def test_override_ticker_only_keeps_looking_up_isin(fd):
    ov = {("ACMX", "XPAR"): m.Override("ACMX", "XPAR", "ACME.PA", None, "")}
    r = m.match_row(row("ACMX", "ACME INDUSTRIES SA", "Nyse Euronext - Euronext Paris", "France"),
                    fd, ov)
    assert (r.yf_ticker, r.isin, r.isin_source, r.match_method) == (
        "ACME.PA", FR_ACME, "financedatabase", "override")


def test_unknown_exchange_is_unmatched(fd):
    r = m.match_row(row("ACME", "ACME INDUSTRIES SA", "Moon Exchange", "France"), fd, {})
    assert r.mic is None and r.yf_ticker is None and r.match_method == "unmatched"


def test_fd_index_drops_invalid_isins(fd):
    assert fd.by_symbol["BRK.PA"][1] is None


# ── GLEIF attachment and report ──────────────────────────────────────────────

def test_attach_gleif_flags_divergence(fd):
    rows = [row("ACME", "ACME INDUSTRIES SA", "Nyse Euronext - Euronext Paris", "France"),
            row("NORD B", "NORDLYS", "Omx Nordic Exchange Copenhagen A/S", "Denmark"),
            row("BWZ", "BWZ", "Xetra", "Germany")]
    maps = [m.match_row(r, fd, {}) for r in rows]
    m.attach_gleif(maps, {FR_ACME: ("LEI1", "FR", "isin_mapping"),
                          DK_NORD: ("LEI2", "CH", "legal_name")})
    assert [x.country_flag for x in maps] == ["match", "divergent", "unknown"]
    assert maps[1].lei_method == "legal_name" and maps[2].lei is None


def test_summary_lists_unmatched(fd):
    maps = [m.match_row(row("ZZZ", "ZEPHYR ROBOTICS", "Nyse Euronext - Euronext Paris", "France"),
                        fd, {}),
            m.match_row(row("ACME", "ACME", "Nyse Euronext - Euronext Paris", "France"), fd, {})]
    text = m.summary(maps)
    assert "unmatched=1 (50.0%)" in text and "ZZZ @ Nyse Euronext - Euronext Paris" in text


def test_to_records_has_spec_columns(fd):
    rec = m.to_records([m.match_row(row("ACME", "ACME", "Xetra", "France"), fd, {})])[0]
    for col in ("as_of_date", "source_ticker", "isin", "isin_source", "yf_ticker", "mic",
                "match_method", "lei", "legal_country", "isin_country", "country_flag"):
        assert col in rec

"""GLEIF legal country (spec S5b): parsing and flags only, fictional LEIs, no network."""
from __future__ import annotations

import json

import pytest

from ingest import gleif as g


@pytest.mark.parametrize("isin, cc", [
    ("FR0000000000", "FR"), ("gb0000000000", "GB"), ("XS0000000000", None),
    ("EU0000000000", None), ("", None), (None, None), ("F", None),
])
def test_isin_country(isin, cc):
    assert g.isin_country(isin) == cc


@pytest.mark.parametrize("isin_cc, legal_cc, flag", [
    ("FR", "FR", "match"), ("fr", "FR", "match"), ("NL", "IT", "divergent"),
    (None, "FR", "unknown"), ("FR", None, "unknown"),
])
def test_country_flag(isin_cc, legal_cc, flag):
    assert g.country_flag(isin_cc, legal_cc) == flag


def test_filter_mapping_keeps_wanted_only():
    lines = ["LEI,ISIN", "LEI0000000000000AAA1,FR0000000001", "LEI0000000000000BBB2,DE0000000002",
             "short"]
    assert g.filter_mapping(iter(lines), {"DE0000000002", "XX"}) == {
        "DE0000000002": "LEI0000000000000BBB2"}


def test_filter_mapping_column_order_and_bad_header():
    assert g.filter_mapping(iter(["ISIN,LEI", "FR1,L1"]), {"FR1"}) == {"FR1": "L1"}
    with pytest.raises(ValueError, match="header"):
        g.filter_mapping(iter(["foo,bar"]), set())


PAYLOAD = {"data": [
    {"id": "LEI0000000000000AAA1", "attributes": {"entity": {
        "legalName": {"name": "Acme Industries S.A."}, "status": "ACTIVE",
        "legalAddress": {"country": "LU"}, "headquartersAddress": {"country": "FR"}}}},
    {"id": "LEI0000000000000BBB2", "attributes": {"entity": {
        "legalName": {"name": "ACME INDUSTRIES SA"}, "status": "INACTIVE",
        "legalAddress": {"country": "FR"}, "headquartersAddress": None}}},
]}


def test_parse_lei_records():
    recs = g.parse_lei_records(PAYLOAD)
    assert recs["LEI0000000000000AAA1"] == {"legal_country": "LU", "hq_country": "FR",
                                             "legal_name": "Acme Industries S.A.",
                                             "status": "ACTIVE"}
    assert recs["LEI0000000000000BBB2"]["hq_country"] is None
    assert g.parse_lei_records({}) == {}


def test_pick_exact_name():
    assert g.pick_exact_name(PAYLOAD, "acme  industries s.a.") == "LEI0000000000000AAA1"
    assert g.pick_exact_name(PAYLOAD, "ACME INDUSTRIES SA") is None   # inactive only
    assert g.pick_exact_name(PAYLOAD, "Acme") is None                 # no fuzzy match


def test_chunks():
    assert list(g.chunks(list("abcde"), 2)) == [["a", "b"], ["c", "d"], ["e"]]


def test_cached_lookups_need_no_network(tmp_path):
    (tmp_path / "isin_lei_subset.csv").write_text("isin,lei\nFR1,LEI0000000000000AAA1\nDE2,\n")
    (tmp_path / "lei_records.json").write_text(json.dumps(
        g.parse_lei_records(PAYLOAD)))
    assert g.isin_to_lei({"FR1", "DE2"}, tmp_path, session=object()) == {
        "FR1": "LEI0000000000000AAA1"}
    assert g.lei_records({"LEI0000000000000AAA1"}, tmp_path, session=object())[
        "LEI0000000000000AAA1"]["legal_country"] == "LU"

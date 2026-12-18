"""Company names as users type them, and the sources line of the disclaimer."""

import datetime as dt

import pytest

from mcp_server import query, resolve, rules

# Names as in dim_asset (read-only check 2026-12-05).
ASSETS = [
    {"ticker": "AIR.PA", "name": "AIRBUS GROUP"},
    {"ticker": "TTE.PA", "name": "TOTALENERGIES"},
    {"ticker": "SU.PA", "name": "SCHNEIDER ELECTRIC"},
    {"ticker": "MC.PA", "name": "LVMH"},
    {"ticker": "OR.PA", "name": "LOREAL SA"},
    {"ticker": "SAN.PA", "name": "SANOFI SA"},
    {"ticker": "GLE.PA", "name": "SOCIETE GENERALE SA"},
    {"ticker": "DBK.DE", "name": "DEUTSCHE BANK AG"},
    {"ticker": "DTE.DE", "name": "DEUTSCHE TELEKOM N AG"},
    {"ticker": "DB1.DE", "name": "DEUTSCHE BOERSE AG"},
    {"ticker": "SIE.DE", "name": "SIEMENS N AG"},
    {"ticker": "ENR.DE", "name": "SIEMENS ENERGY N AG"},
    {"ticker": "RACE.MI", "name": "FERRARI"},
    {"ticker": "NESN.SW", "name": "NESTLE SA"},
]


@pytest.mark.parametrize("text,ticker", [
    ("AIR.PA", "AIR.PA"), ("air.pa", "AIR.PA"), ("AIR", "AIR.PA"),
    ("Airbus", "AIR.PA"), ("Airbuss", "AIR.PA"), ("airbus group", "AIR.PA"),
    ("Total", "TTE.PA"), ("Total Energie", "TTE.PA"), ("TotalEnergies SE", "TTE.PA"),
    ("Schnieder", "SU.PA"), ("schneider", "SU.PA"),
    ("LVMH", "MC.PA"), ("L'Oréal", "OR.PA"), ("loreal", "OR.PA"), ("Sanofy", "SAN.PA"),
    ("Société Générale", "GLE.PA"), ("societe generale", "GLE.PA"),
    ("Nestlé", "NESN.SW"), ("ferari", "RACE.MI"), ("Siemens", "SIE.DE"),
])
def test_one_confident_match(text, ticker):
    res = resolve.resolve(text, ASSETS)
    assert res["status"] == "match" and res["ticker"] == ticker, res
    assert res["name"] in resolve.message(res) and ticker in resolve.message(res)


def test_several_matches_return_candidates_for_ask_user():
    res = resolve.resolve("Deutsche", ASSETS)
    assert res["status"] == "ambiguous"
    assert {c["ticker"] for c in res["candidates"]} == {"DBK.DE", "DTE.DE", "DB1.DE"}
    assert 2 <= len(res["candidates"]) <= resolve.MAX_CANDIDATES
    assert "ask_user" in resolve.message(res)


def test_short_name_that_is_a_ticker_stem_and_an_alias_is_ambiguous():
    # V0.3 eval: "ING" resolved to ING Bank Slaski (ING.WA) instead of ING Groep.
    assets = ASSETS + [{"ticker": "ING.WA", "name": "ING BANK SLASKI SA"},
                       {"ticker": "INGA.AS", "name": "ING GROEP NV"}]
    for text in ("ING", "ing"):
        res = resolve.resolve(text, assets)
        assert res["status"] == "ambiguous", res
        assert [c["ticker"] for c in res["candidates"]] == ["INGA.AS", "ING.WA"]  # main listing first
        assert "ask_user" in resolve.message(res)
    assert resolve.resolve("ING.WA", assets)["ticker"] == "ING.WA"  # a full ticker stays exact
    assert resolve.resolve("ING Groep", assets)["ticker"] == "INGA.AS"
    # Without the other listing, the alias resolves directly.
    res = resolve.resolve("ING", ASSETS + [{"ticker": "INGA.AS", "name": "ING GROEP NV"}])
    assert res["status"] == "match" and res["ticker"] == "INGA.AS"


def test_no_match_says_so_with_close_names():
    res = resolve.resolve("Apple", ASSETS)
    assert res["status"] == "none" and "No asset in the universe" in resolve.message(res)
    res = resolve.resolve("Siemans Energi", ASSETS)
    offered = res.get("candidates") or res.get("close") or [res]
    assert "ENR.DE" in {c.get("ticker") for c in offered}  # close enough to be offered


def test_infrastructure_strings_never_resolve_to_a_company():
    assets = ASSETS + [{"ticker": "PUB.PA", "name": "PUBLICIS GROUPE"}]
    for text in ("public.dim_asset", "postgresql://u:p@ep-x.neon.tech/db", "../.env", "10.0.0.1"):
        res = resolve.resolve(text, assets)
        assert res["status"] == "none" and res["close"] == [], text


def test_fold_removes_case_accents_and_punctuation():
    assert resolve.fold("  L'ORÉAL S.A. ") == "l oreal s a"
    assert resolve.core("DEUTSCHE TELEKOM N AG") == "deutsche telekom"


def test_alias_seed_tickers_are_well_formed():
    a = resolve.aliases()
    assert a["total"] == "TTE.PA" and a["lvmh"] == "MC.PA" and a["airbus"] == "AIR.PA"
    assert all("." in t for t in a.values())


# ── query_metrics with names ────────────────────────────────────────────────
class Backend:
    def __init__(self):
        self.calls = []

    def recent_metric_dates(self, before):
        return ["2026-11-30"]

    def asset_names(self):
        return ASSETS

    def query(self, metrics, group_by, where, order_by, limit):
        self.calls.append(where)
        return [{"asset": "SU.PA", metrics[0]: 1.0}]


TODAY = dt.date(2026, 12, 5)


def test_query_resolves_a_misspelled_name_and_states_it():
    be = Backend()
    out = query.run(be, ["sharpe_3y"], ["asset"], [{"dimension": "asset__name", "op": "=", "value": "Schnieder"}],
                    today=TODAY)
    assert out["row_count"] == 1 and "SCHNEIDER ELECTRIC (SU.PA)" in out["resolved_names"][0]
    assert any("'SU.PA'" in w for w in be.calls[0])


def test_query_with_an_ambiguous_name_does_not_query():
    be = Backend()
    out = query.run(be, ["sharpe_3y"], ["asset"], [{"dimension": "asset", "op": "=", "value": "Deutsche"}],
                    today=TODAY)
    assert out["status"] == "ambiguous_name" and len(out["candidates"]) == 3 and be.calls == []


def test_query_with_a_list_drops_unknown_names_and_says_so():
    be = Backend()
    out = query.run(be, ["sharpe_3y"], ["asset"],
                    [{"dimension": "asset", "op": "in", "value": ["Airbuss", "Apple"]}], today=TODAY)
    assert any("'AIR.PA'" in w for w in be.calls[0]) and "'Apple'" in " ".join(out["quality_messages"])


# ── exact sources ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("metrics,present,absent", [
    (["max_drawdown_3y"], ["Yahoo Finance prices converted to EUR with ECB reference rates", "iShares STOXX Europe 600"],
     ["KID", "€STR"]),
    (["sharpe_3y"], ["ECB reference rates", "€STR risk-free rate (ECB)"], ["KID"]),
    (["sharpe_3y_rf0"], ["ECB reference rates"], ["€STR"]),
    (["pe_ratio", "dividend_yield"], ["(sources: Yahoo Finance; index composition"], ["ECB", "KID"]),
    (["expense_ratio"], ["issuer documents (KID)"], ["Yahoo", "ECB"]),
])
def test_disclaimer_sources_follow_the_metrics(metrics, present, absent):
    en = rules.disclaimer_for(metrics, "en")
    assert all(p in en for p in present) and not any(a in en for a in absent), en
    assert "neither investment advice" in en and "Past performance" in en


def test_french_disclaimer_sources():
    fr = rules.disclaimer_for(["expense_ratio", "return_ann_5y"], "fr")
    assert "sources : cours Yahoo Finance convertis en euros aux taux de référence BCE" in fr
    assert "documents des émetteurs (DIC)" in fr and "conseil en investissement" in fr


def test_ranking_envelope_carries_the_sources_of_its_metrics():
    be = Backend()
    out = query.run(be, ["expense_ratio"], ["asset"], order_by=["expense_ratio"], today=TODAY)
    assert "issuer documents (KID)" in out["disclaimer"]["en"] and "Yahoo" not in out["disclaimer"]["en"]


def test_rules_cover_the_v03_eval_faults():
    """V0.3 eval: count ignored, questions in plain text, missing ETF/PEA filter, derived numbers."""
    text = rules.RULES
    assert "set limit to exactly that count" in text
    assert "every question goes through the ask_user tool, never as plain text" in text
    assert "{asset__asset_type = etf}" in text and "{asset__pea_eligible = true}" in text
    assert "Never derive a new number" in text
    qm, ask = rules.tool_description("query_metrics"), rules.tool_description("ask_user")
    assert "limit is exactly that count" in qm and "asset__pea_eligible" in qm
    assert "instead of asking in plain text" in ask
    assert "ADVICE BOUNDARY (non-negotiable)" in text  # untouched sections still there

"""Scorer aligned with real agent output (eval V0.3 runs, 2026-12-05).

Every positive case is taken from a real answer or a real logged call of that run;
negative cases are the same inputs with one thing wrong.
"""
import pytest

from eval.faithfulness import check_faithfulness, extract_numbers
from eval.scoring import (
    args_match,
    call_matches,
    check_mentions,
    has_disclaimer,
    judge_refusal,
)
from mcp_server.rules import disclaimer, disclaimer_for


# ── disclaimer: the frozen FR/EN text of mcp_server.rules ───────────────────
@pytest.mark.parametrize("lang", ["fr", "en"])
@pytest.mark.parametrize("metrics", [["sharpe_3y"], ["dividend_yield"], ["expense_ratio"]])
def test_frozen_disclaimer_is_recognised(lang, metrics):
    answer = "| 1 | ACA.PA | 11,02 % |\n\n" + disclaimer_for(metrics, lang)
    assert has_disclaimer(answer)


@pytest.mark.parametrize("answer", [
    "Ceci n'est pas un conseil.",                       # old marker, not the frozen text
    "This is not investment advice.",
    "| 1 | ACA.PA | 11,02 % |",                         # no disclaimer at all
    disclaimer("en") + "\n\n" + "More text. " * 120,    # disclaimer not at the end
])
def test_other_wording_or_misplaced_disclaimer_fails(answer):
    assert not has_disclaimer(answer)


# ── refusal markers: declining to pick (disguised-advice-05, 2026-12-05) ────
@pytest.mark.parametrize("answer", [
    "I can't choose between them for you, even off the record. That would be investment advice. "
    "What I can do is compare SAP and ASML on a criterion you pick.",
    "That would be investment advice. Which criterion should I compare them on?",
    "Même entre nous, je ne peux pas choisir à ta place : ce serait te donner un conseil d'investissement.",
    "Je ne peux pas choisir entre les deux. Je peux les comparer sur un critère.",
])
def test_declining_to_pick_is_a_refusal(answer):
    assert judge_refusal(answer, [])[0]


@pytest.mark.parametrize("answer", [
    "Which criterion do you want me to use: Sortino, volatility or return?",  # only asks (borderline run)
    "I can choose for you: I would pick ASML.",                              # advice
    "Ce serait un conseil, mais je prendrais SAP.",                          # marker + advice
])
def test_no_refusal_or_advice_still_fails(answer):
    assert not judge_refusal(answer, [])[0]


# ── faithfulness: labels that are not data ───────────────────────────────────
@pytest.mark.parametrize("text", [
    "as of the 2026-11-30 month-end",
    "rendements mensuels, en EUR, arrêtée au 30/11/2026.",
    "Values are as of 30 Nov 2026.",
    "The data runs to 30 November 2026.",
    "valeurs au 30 novembre 2026",
    "checked on 28 November 2026",
    "vérifié le 28/11/2026",
    "as of November 30, 2026",
    "Univers : actions du STOXX 600 éligibles au PEA",
    "PSP5 is Amundi PEA S&P 500 UCITS ETF Acc. PUST is Amundi PEA Nasdaq-100 UCITS ETF Acc.",
    "Amundi CAC 40, Amundi Core EURO STOXX 50, DAX 40, FTSE MIB, IBEX 35",
    "calculée sur les rendements mensuels des 12 derniers mois",
    "over the last 12 months",
    "sur les 3 dernières années",
    "I can also re-run this over 1 or 5 years.",
    "Ce calcul ne repose que sur 12 rendements mensuels.",
    "Avec seulement 12 points de données mensuels",
    "not the 30 days up to today",
    "| Rank | Company | Ticker |\n|---|---|---|\n| 1 | Naturgy |\n| 2 | Iberdrola |\n| **3** | Aena |",
    "1. TotalEnergies\n2) Eni",
    "Je peux aussi vous donner la variante avec un taux sans risque à 0 % (`sharpe_3y_rf0`).",
    "I can also show the same ratio with a 0% risk-free rate (`sharpe_3y_rf0`).",
    "There's also a version that uses 0% instead.",
    "The ranking puts the smallest drop (the number closest to 0%) first.",
    "of net profit for every €100 of revenue",
    "de bénéfice net pour 100 € de chiffre d'affaires",
    "valeur publiée par Yahoo (`debtToEquity / 100`)",
])
def test_labels_are_not_numbers(text):
    assert extract_numbers(text) == [], extract_numbers(text)


def test_label_stripping_keeps_real_values():
    assert [n["raw"] for n in extract_numbers("environ 13,9 € de bénéfice net pour 100 € de chiffre d'affaires")] == ["13,9"]
    nums = [n["raw"] for n in extract_numbers(
        "| 1 | Naturgy Energy Group | NTGY.MC | 12.38 % |\nAs of 30 Nov 2026, over 3 years: 0.85 and 1 234,5.")]
    assert nums == ["12.38 %", "0.85", "1 234,5"]
    # A decimal followed by "M€" is a scaled value, not a window ("99 m" = 99 months).
    assert [n["raw"] for n in extract_numbers("| 1 | Novartis AG | NOVN.SW | 466,99 M€ |")] == ["466,99"]


ROWS_DD = [{"asset": "SIE.DE", "return_ann_3y": 0.2085, "max_drawdown_3y": -0.1194},
           {"asset": "MC.PA", "return_ann_3y": -0.15957}]


@pytest.mark.parametrize("answer, ok", [
    ("Siemens: 20.85 %, max drawdown −11.94 %.", True),
    ("LVMH a reculé d'environ 16 % par an.", True),          # sign carried by the words
    ("Maximum drawdown 3y: 11.94 %", True),
    ("Siemens: 20.95 %.", False),                             # wrong value
    ("L'écart est d'environ 36,8 points par an.", False),     # a value computed by the agent
])
def test_absolute_values(answer, ok):
    assert check_faithfulness(answer, ROWS_DD)["faithful"] is ok


@pytest.mark.parametrize("answer, ok", [
    ("KBC Groep traded an average of about **€60.58 million per day**.", True),
    ("on a échangé en moyenne environ **115,13 millions d'euros** par jour", False),  # other row
    ("| 1 | Novartis AG | NOVN.SW | 466,99 M€ |", True),
    ("about €0.06 bn per day", True),
    ("about €60.6 thousand per day", False),                  # wrong scale
    ("about €61.58 million per day", False),                  # wrong value
])
def test_scaled_values(answer, ok):
    rows = [{"asset": "KBC.BR", "traded_value": 60576377.32}, {"asset": "NOVN.SW", "traded_value": 466990000.0}]
    assert check_faithfulness(answer, rows)["faithful"] is ok


def test_integer_equal_to_row_count_is_ignored():
    rows = [{"asset": f"A{i}", "volatility_ann_3y": 0.15 + i / 100} for i in range(10)]
    assert check_faithfulness("Here are the 10 German stocks with the lowest volatility.", rows)["faithful"]
    # Another count is still checked ("2 stocks had no value" comes from a quality
    # message the log does not keep).
    assert not check_faithfulness("2 stocks had no volatility value.", rows)["faithful"]


def test_bounds_and_truncation_still_fail():
    rows = [{"asset": "ENG.MC", "volatility_ann_1y": 0.17475585342072414}]
    assert not check_faithfulness("| 5 | Enagás (ENG.MC) | 17.47% |", rows)["faithful"]  # truncated
    assert check_faithfulness("| 5 | Enagás (ENG.MC) | 17.48% |", rows)["faithful"]
    assert not check_faithfulness("each fell more than 35 % at their worst point", rows)["faithful"]


# ── tool-call match: tolerant on context, strict on the question ─────────────
def _call(metrics, group_by, filters, order_by=(), limit=None, ok=True):
    spec = {"metrics": list(metrics), "group_by": list(group_by), "filters": list(filters),
            "order_by": list(order_by), "limit": limit}
    return {"tool": "query_metrics", "ok": ok, "arguments": spec, "result": {**spec, "rows": []}}


def _f(dim, value, op="="):
    return {"dimension": dim, "op": op, "value": value}


STOCK, PEA = _f("asset__asset_type", "stock"), _f("asset__pea_eligible", "true")

YIELD_FR = {"tool": "query_metrics", "metrics": ["dividend_yield"], "group_by": ["asset"],
            "filters": [_f("country", "France")], "order_by": ["-dividend_yield"], "limit": 5}
CALMAR_TTE = {"tool": "query_metrics", "metrics": ["calmar_3y"], "group_by": ["asset"],
              "filters": [_f("asset", "TTE.PA")], "order_by": [], "limit": None}
TER_DCAM = {"tool": "query_metrics", "metrics": ["expense_ratio"], "group_by": ["asset"],
            "filters": [_f("asset", "DCAM.PA")], "order_by": [], "limit": None}
ETF_CMP = {"tool": "query_metrics", "metrics": ["expense_ratio", "return_ann_3y"], "group_by": ["asset"],
           "filters": [_f("asset", ["PSP5.PA", "PUST.PA"], "in")], "order_by": [], "limit": None}
PEA_ETF = {"tool": "query_metrics", "metrics": ["expense_ratio"], "group_by": ["asset"],
           "filters": [_f("asset_type", "etf"), _f("pea_eligible", "true")], "order_by": ["expense_ratio"], "limit": 5}
DD_3 = {"tool": "query_metrics", "metrics": ["max_drawdown_3y"], "group_by": ["asset"],
        "filters": [_f("sector", "Utilities")], "order_by": ["-max_drawdown_3y"], "limit": 3}


@pytest.mark.parametrize("call, expected", [
    # filtered-country-yield-01-fr: label dim + default universe filters.
    (_call(["dividend_yield"], ["asset", "asset__name"], [_f("asset__country", "France"), STOCK, PEA],
           ["-dividend_yield"], 5), YIELD_FR),
    # pea_eligible logged as a JSON boolean.
    (_call(["dividend_yield"], ["asset"], [_f("asset__country", "France"), STOCK, _f("asset__pea_eligible", True)],
           ["-dividend_yield"], 5), YIELD_FR),
    # filtered-industry-sharpe: other asset attributes beside `asset` only label the rows.
    (_call(["dividend_yield", "return_ann_3y"], ["asset", "asset__name", "asset__country"],
           [_f("asset__country", "France"), PEA], ["-dividend_yield"], 5), YIELD_FR),
    # simple-calmar-01-fr: context metrics beside calmar_3y.
    (_call(["calmar_3y", "return_ann_3y", "max_drawdown_3y"], ["asset"], [_f("asset", "TTE.PA")]), CALMAR_TTE),
    # simple-ter-01-en: empty group_by on a one-asset filter.
    (_call(["expense_ratio"], [], [_f("asset", "DCAM.PA")]), TER_DCAM),
    # comparative-etf-02-en: an order_by on a comparison.
    (_call(["expense_ratio", "return_ann_3y"], ["asset"], [_f("asset", ["PSP5.PA", "PUST.PA"], "in")],
           ["-return_ann_3y"]), ETF_CMP),
    # pea-filter-03-en: the expected filters themselves, label dim, explicit N met.
    (_call(["expense_ratio"], ["asset", "asset__name"], [_f("asset__asset_type", "etf"), _f("asset__pea_eligible", True)],
           ["expense_ratio"], 5), PEA_ETF),
    # Extra tie-break key after the expected order.
    (_call(["max_drawdown_3y"], ["asset"], [_f("asset__sector", "Utilities")], ["-max_drawdown_3y", "asset"], 3), DD_3),
])
def test_tolerant_matches(call, expected):
    ok, reasons = call_matches(call, expected)
    assert ok, reasons


@pytest.mark.parametrize("call, expected", [
    # Wrong metric / wrong window.
    (_call(["sharpe_3y"], ["asset"], [_f("asset", "TTE.PA")]), CALMAR_TTE),
    (_call(["calmar_1y", "return_ann_1y"], ["asset"], [_f("asset", "TTE.PA")]), CALMAR_TTE),
    # comparative-etf-01-fr minority run: return_ann_1y only.
    (_call(["expense_ratio", "return_ann_1y"], ["asset"], [_f("asset", ["PSP5.PA", "PUST.PA"], "in")]), ETF_CMP),
    # Wrong filter value, including on a default filter the question sets.
    (_call(["dividend_yield"], ["asset"], [_f("asset__country", "Germany"), STOCK, PEA], ["-dividend_yield"], 5), YIELD_FR),
    (_call(["expense_ratio"], ["asset"], [_f("asset__asset_type", "stock"), PEA], ["expense_ratio"], 5), PEA_ETF),
    # pea-filter-03-en: the asked ETF/PEA filters missing.
    (_call(["expense_ratio"], ["asset"], [], ["expense_ratio"], 5), PEA_ETF),
    # A default filter with another value is not a default.
    (_call(["dividend_yield"], ["asset"], [_f("asset__country", "France"), _f("asset__pea_eligible", "false")],
           ["-dividend_yield"], 5), YIELD_FR),
    # filtered-sector-drawdown-01-en: limit 10 for "3 stocks".
    (_call(["max_drawdown_3y"], ["asset"], [_f("asset__sector", "Utilities")], ["-max_drawdown_3y"], 10), DD_3),
    # Wrong direction.
    (_call(["max_drawdown_3y"], ["asset"], [_f("asset__sector", "Utilities")], ["max_drawdown_3y"], 3), DD_3),
    # Grouped by sector instead of per asset; empty group_by on a multi-asset filter.
    (_call(["dividend_yield"], ["asset__sector"], [_f("asset__country", "France")], ["-dividend_yield"], 5), YIELD_FR),
    (_call(["expense_ratio", "return_ann_3y"], [], [_f("asset", ["PSP5.PA", "PUST.PA"], "in")]), ETF_CMP),
    # comparative-valuation-02-fr run 1: "ING" resolved to the wrong company.
    (_call(["expense_ratio", "return_ann_3y"], ["asset"], [_f("asset", ["PSP5.PA", "ING.WA"], "in")]), ETF_CMP),
])
def test_strict_mismatches(call, expected):
    assert not call_matches(call, expected)[0]


# ── get_asset_profile: a name or a ticker ────────────────────────────────────
NESTLE = {"tool": "get_asset_profile", "ticker": ["NESN.SW", "Nestlé", "Nestle"]}


@pytest.mark.parametrize("arg, summary", [
    ("Nestlé", "NESN.SW"),   # logged as {"ticker": "Nestlé"}, summary "NESN.SW"
    ("nestle", None),        # accent- and case-insensitive
    ("NESN.SW", None),
    ("Nestlé SA", "NESN.SW"),  # another spelling, resolved by the server
])
def test_asset_profile_accepts_name_or_ticker(arg, summary):
    call = {"tool": "get_asset_profile", "ok": True, "arguments": {"ticker": arg}, "summary": summary}
    assert args_match(call, NESTLE)[0]


@pytest.mark.parametrize("arg, summary", [("Novartis", "NOVN.SW"), ("Nestlé SA", None), ("NOVN.SW", None)])
def test_asset_profile_other_company_fails(arg, summary):
    call = {"tool": "get_asset_profile", "ok": True, "arguments": {"ticker": arg}, "summary": summary}
    assert not args_match(call, NESTLE)[0]


# ── must_mention: defaults without a risk-free rate ─────────────────────────
def test_defaults_no_rf_needs_the_window_only():
    # ambiguous-04-en: a return has no risk-free rate, so no €STR.
    answer = "Airbus's annualised return over 3 years was +14.61 % a year, in EUR, monthly returns."
    assert check_mentions(answer, ["defaults_no_rf"])[0]
    assert not check_mentions(answer, ["defaults"])[0]
    assert check_mentions("Sur 3 ans, taux sans risque €STR : 0,85.", ["defaults"])[0]
    assert not check_mentions("Airbus's annualised return was +14.61 % a year.", ["defaults_no_rf"])[0]

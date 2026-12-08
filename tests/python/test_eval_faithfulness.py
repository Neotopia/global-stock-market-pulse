"""Faithfulness checker (eval/faithfulness.py)."""
from eval.faithfulness import check_faithfulness, extract_numbers

ROWS = [{"asset": "TTE.PA", "sharpe_3y": 0.8473, "volatility_ann_3y": 0.2215, "avg": 1234567.8}]


def test_extract_fr_and_en_formats():
    vals = {(n["value"], n["percent"]) for n in extract_numbers("Sharpe 0,85 ; vol 22,2 % ; 1 234 567,8 € ; -4.5%")}
    assert (0.85, False) in vals and (22.2, True) in vals and (1234567.8, False) in vals and (-4.5, True) in vals
    assert {n["value"] for n in extract_numbers("1,234,567.8 EUR")} == {1234567.8}


def test_rounded_and_percent_values_are_supported():
    r = check_faithfulness("Le Sharpe 3 ans de TotalEnergies est 0,85 et sa volatilité 22,2 %.", ROWS)
    assert r["faithful"], r
    assert r["n_numbers"] == 2
    assert check_faithfulness("Sharpe of 0.847, volatility 22.15%.", ROWS)["faithful"]


def test_wrong_number_is_flagged():
    r = check_faithfulness("The Sharpe ratio is 0.91.", ROWS)
    assert not r["faithful"] and r["unsupported"] == ["0.91"]
    assert r["score"] == 0.0
    # Rounded too coarsely in the wrong direction: 0.8473 is not 0.84.
    assert not check_faithfulness("Sharpe 0.84", ROWS)["faithful"]


def test_question_numbers_years_and_list_markers_are_ignored():
    answer = "Top 5 in 2026:\n1. TotalEnergies: 0.85\n2. ..."
    r = check_faithfulness(answer, ROWS, question="Which 5 Energy stocks have the highest 3-year Sharpe?")
    assert r["faithful"] and r["n_numbers"] == 1


def test_no_numbers_is_faithful():
    r = check_faithfulness("I can't give that.", ROWS)
    assert r["faithful"] and r["n_numbers"] == 0


def test_counts_from_tool_messages_are_supported():
    answer = "Allianz: 15.03 %.\n- 2 stocks had no value for this window and were left out."
    rows = [{"asset": "ALV.DE", "volatility_ann_3y": 0.1503}]
    assert not check_faithfulness(answer, rows)["faithful"]
    msgs = ["2 row(s) without a value for the criterion were left out of the ranking."]
    assert check_faithfulness(answer, rows, messages=msgs)["faithful"]


def test_en_thousands_without_decimals():
    rows = [{"asset": "KBC.BR", "avg_traded_value_1m": 60576377.0}]
    assert check_faithfulness("Average daily traded value: €60,576,377.", rows)["faithful"]
    assert extract_numbers("€60,576,377")[0]["value"] == 60576377

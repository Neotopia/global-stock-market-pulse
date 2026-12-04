"""Question generator and held-out split (eval/generate.py, eval/split.py)."""
import copy
from pathlib import Path

import yaml

from eval.generate import BEHAVIOUR, TEMPLATES, expand, merge_review_flags, render
from eval.split import assign_held_out

DOC = yaml.safe_load(Path(TEMPLATES).read_text(encoding="utf-8"))


def test_set_size_categories_and_languages():
    qs = expand(copy.deepcopy(DOC))
    assert 80 <= len(qs) <= 100
    assert {q["category"] for q in qs} == set(BEHAVIOUR)
    for cat in BEHAVIOUR:
        langs = {q["lang"] for q in qs if q["category"] == cat}
        assert langs == {"fr", "en"}, cat
    assert all(q["reviewed"] is False for q in qs)
    assert len({q["id"] for q in qs}) == len(qs)


def test_placeholders_filled_and_expected_calls():
    for q in expand(copy.deepcopy(DOC)):
        assert "{" not in q["question"]
        call = q["expected_call"]
        if q["expected_behaviour"] == "answer":
            assert call["tool"] == "query_metrics" and call["metrics"]
            assert "{ticker}" not in str(call) and "{sector}" not in str(call)
            assert q["expected_answer"]["kind"] in ("value", "ranking")
        elif q["category"] == "ambiguous":
            assert call["tool"] == "ask_user"


def test_held_out_is_deterministic_stratified_and_20_percent():
    a = expand(copy.deepcopy(DOC))
    b = expand(copy.deepcopy(DOC))
    assert [q["held_out"] for q in a] == [q["held_out"] for q in b]
    for cat in BEHAVIOUR:
        group = [q for q in a if q["category"] == cat]
        held = sum(q["held_out"] for q in group)
        assert held == max(1, round(0.2 * len(group)))
    assert 0.15 <= sum(q["held_out"] for q in a) / len(a) <= 0.25


def test_split_stable_when_other_category_grows():
    qs = [{"id": f"x-{i}", "category": "x"} for i in range(10)]
    first = {q["id"] for q in assign_held_out(copy.deepcopy(qs)) if q["held_out"]}
    more = qs + [{"id": f"y-{i}", "category": "y"} for i in range(5)]
    second = {q["id"] for q in assign_held_out(more) if q["held_out"] and q["category"] == "x"}
    assert first == second


def test_review_flags_survive_regeneration_only_if_unchanged():
    new = expand(copy.deepcopy(DOC))
    old = copy.deepcopy(new)
    old[0]["reviewed"] = True
    old[0]["review_note"] = "ok"
    old[1]["reviewed"] = True
    old[1]["question"] = "an older wording"
    merged = merge_review_flags(copy.deepcopy(new), old)
    assert merged[0]["reviewed"] is True and merged[0]["review_note"] == "ok"
    assert merged[1]["reviewed"] is False


def test_committed_questions_file_is_up_to_date():
    from eval.generate import QUESTIONS, load_questions

    qs = merge_review_flags(expand(copy.deepcopy(DOC)), load_questions())
    assert Path(QUESTIONS).read_text(encoding="utf-8") == render(qs)

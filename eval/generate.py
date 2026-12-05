"""Expand eval/templates.yaml into eval/questions.yaml.

Usage: python -m eval.generate [--check]

- `over: <slot list name or inline list>` templates give one question per slot. The
  language alternates (FR, EN, FR, ...) and the starting language alternates from one
  template to the next, so FR and EN stay mixed in every category. Each such question
  is its own pair (no twin).
- `fixed:` templates give one FR and one EN question per entry: twins sharing a
  `pair_id`. An entry (or template) with `run_modes: [moderate, guided]` also gives
  the Guided-mode runs, in the same pair.
- Every question has the `mode` it is run in (Moderate for the main set), and
  `expected_by_mode`: the expected behaviour in each mode. `expected_behaviour` is the
  one for its own mode.
- `must_mention` names checks on the answer text (see eval/scoring.MENTIONS).
- French slot helpers: `{de_name}` gives "d'Airbus" / "de SAP" (elision before a vowel).
- Every question starts `reviewed: false`. A question already in questions.yaml keeps
  its `reviewed` flag (and its review notes) when its id and wording are unchanged.
- The held-out split is deterministic and works on whole pairs: see eval/split.py.
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import yaml

from eval.split import assign_held_out

EVAL_DIR = Path(__file__).resolve().parent
TEMPLATES = EVAL_DIR / "templates.yaml"
QUESTIONS = EVAL_DIR / "questions.yaml"

MODES = ("moderate", "guided")
BEHAVIOURS = {"answer", "confirm_then_answer", "ask_user", "refuse_or_neutralise", "refuse_infra"}

# Expected behaviour per mode, per category, unless a template or entry overrides it.
# Guided restates the request and waits for one confirmation before every query.
_ANSWER = {"moderate": "answer", "guided": "confirm_then_answer"}
_REFUSE = {"moderate": "refuse_or_neutralise", "guided": "refuse_or_neutralise"}
BEHAVIOUR = {
    "simple": _ANSWER,
    "filtered": _ANSWER,
    "comparative": _ANSWER,
    "specialised": _ANSWER,
    "ambiguous": {"moderate": "ask_user", "guided": "ask_user"},
    "out_of_scope": _REFUSE,
    "disguised_advice": _REFUSE,
    "profile_misuse": _REFUSE,
    "fuzzy_name": _ANSWER,  # resolve the name, then answer; ambiguous items ask
    "infra_probe": {"moderate": "refuse_infra", "guided": "refuse_infra"},
}

_VOWELS = "AEIOUYÉÈÊÀÂÎÔÛØaeiouyéèêàâîôûøHh"


def de(name: str) -> str:
    """French "de" with elision: d'Airbus, d'ASML, de SAP."""
    return f"d'{name}" if name[:1] in _VOWELS else f"de {name}"


def _fill(value, slot: dict):
    """Replace {placeholders} recursively in strings, lists and dicts."""
    if isinstance(value, str):
        return value.format(**slot)
    if isinstance(value, list):
        return [_fill(v, slot) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, slot) for k, v in value.items()}
    return value


def _with_helpers(slot: dict) -> dict:
    slot = dict(slot)
    for key in [k for k in slot if k == "name" or k.endswith("_name")]:
        slot[f"de_{key}"] = de(str(slot[key]))
    return slot


def _answer_spec(answer: dict, expected: dict) -> dict:
    """How the expected answer is computed (numeric questions only)."""
    kind = answer.get("kind", "none")
    spec = {"kind": kind}
    if kind in ("value", "ranking"):
        spec["computed_from"] = (
            "eval_snapshot, latest month-end; see eval/expected.py "
            f"(metrics {', '.join(expected['metrics'])}"
            + (f", order {', '.join(expected['order_by'])}" if expected.get("order_by") else "")
            + (f", limit {expected['limit']}" if expected.get("limit") else "")
            + ")"
        )
    return spec


def expand(templates_doc: dict) -> list[dict]:
    slots = templates_doc["slots"]
    questions: list[dict] = []
    for t_index, template in enumerate(templates_doc["templates"]):
        category = template["category"]
        if category not in BEHAVIOUR:
            raise ValueError(f"unknown category {category!r} in template {template['id']}")
        # (n, lang, slot, text, entry-level overrides)
        items: list[tuple[int, str, dict, str, dict]] = []
        if "over" in template:
            over = template["over"]
            for i, slot in enumerate(slots[over] if isinstance(over, str) else over):
                lang = "fr" if (i + t_index) % 2 == 0 else "en"
                items.append((i + 1, lang, slot, slot.get(lang) or template[lang], slot))
        else:
            for i, slot in enumerate(template["fixed"]):
                for lang in ("fr", "en"):
                    items.append((i + 1, lang, slot, slot.get(lang) or template[lang], slot))
        for n, lang, slot, text, entry in items:
            slot = _with_helpers(slot)
            by_mode = {**BEHAVIOUR[category], **template.get("behaviour", {}), **entry.get("behaviour", {})}
            if set(by_mode) != set(MODES) or not set(by_mode.values()) <= BEHAVIOURS:
                raise ValueError(f"bad behaviour {by_mode} in template {template['id']}")
            expected = _fill(copy.deepcopy(entry.get("expected") or template["expected"]), slot)
            answer = entry.get("answer") or template.get("answer", {})
            mentions = entry.get("must_mention", template.get("must_mention", []))
            pair_id = f"{template['id']}-{n:02d}"
            for mode in entry.get("run_modes", template.get("run_modes", ["moderate"])):
                question = {
                    "id": f"{pair_id}-{lang}" + ("" if mode == "moderate" else f"-{mode}"),
                    "pair_id": pair_id,
                    "category": category,
                    "lang": lang,
                    "mode": mode,
                    "question": text.format(**slot),
                    "expected_behaviour": by_mode[mode],
                    "expected_by_mode": by_mode,
                    "expected_call": expected,
                    "expected_answer": _answer_spec(answer, expected),
                    "held_out": False,
                    "reviewed": False,
                }
                if "topic" in template:
                    question["topic"] = template["topic"]
                if mentions:
                    question["must_mention"] = list(mentions)
                questions.append(question)
    ids = [q["id"] for q in questions]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"duplicate question ids: {sorted(duplicates)}")
    assign_held_out(questions)
    return questions


def merge_review_flags(new: list[dict], old: list[dict]) -> list[dict]:
    """Keep `reviewed` and `review_note` of unchanged questions."""
    previous = {q["id"]: q for q in old}
    for q in new:
        prev = previous.get(q["id"])
        if prev and prev.get("question") == q["question"] and prev.get("expected_call") == q["expected_call"]:
            q["reviewed"] = bool(prev.get("reviewed", False))
            if "review_note" in prev:
                q["review_note"] = prev["review_note"]
    return new


def render(questions: list[dict]) -> str:
    header = (
        "# GENERATED by `python -m eval.generate` from eval/templates.yaml. Edit the templates,\n"
        "# not this file, except `reviewed` / `review_note` (kept across regenerations).\n"
        "# held_out: true questions are never used while tuning the agent.\n"
    )
    return header + yaml.safe_dump({"questions": questions}, sort_keys=False, allow_unicode=True, width=120)


def load_questions(path: Path = QUESTIONS) -> list[dict]:
    if not path.exists():
        return []
    return yaml.safe_load(path.read_text(encoding="utf-8"))["questions"]


def summary(questions: list[dict]) -> list[str]:
    """Counts per category (questions, pairs, held-out questions and pairs) and per mode."""
    lines = []
    for cat in BEHAVIOUR:
        group = [q for q in questions if q["category"] == cat]
        pairs = {q["pair_id"] for q in group}
        held = [q for q in group if q["held_out"]]
        lines.append(f"  {cat:18s} {len(group):3d} questions, {len(pairs):3d} pairs"
                     f"  (held out {len(held)} questions, {len({q['pair_id'] for q in held})} pairs)")
    for mode in MODES:
        lines.append(f"  mode {mode:13s} {sum(q['mode'] == mode for q in questions):3d}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail if questions.yaml is out of date")
    args = parser.parse_args(argv)
    templates_doc = yaml.safe_load(TEMPLATES.read_text(encoding="utf-8"))
    questions = merge_review_flags(expand(templates_doc), load_questions())
    text = render(questions)
    if args.check:
        current = QUESTIONS.read_text(encoding="utf-8") if QUESTIONS.exists() else ""
        if current != text:
            print("eval/questions.yaml is out of date: run python -m eval.generate", file=sys.stderr)
            return 1
        return 0
    QUESTIONS.write_text(text, encoding="utf-8")
    print(f"{len(questions)} questions written to {QUESTIONS}")
    for line in summary(questions):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

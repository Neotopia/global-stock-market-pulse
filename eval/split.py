"""Deterministic held-out split (20 %), on whole pairs, stratified by category.

FR/EN twins (and the Guided-mode runs of the same item) share a `pair_id`: they are
held out together, so a tuned agent never sees the twin of a held-out question.

Within each category, the pairs are sorted by sha256(SPLIT_SEED + pair_id) and taken
in that order until the held-out questions reach round(20 % x n) (at least one pair
per category; a pair that would overshoot the target is skipped). Adding a question to
another category never moves an existing one. Held-out questions are never used while
tuning the agent.
"""

from __future__ import annotations

import hashlib

SPLIT_SEED = "l6b-2026-12"
HELD_OUT_FRACTION = 0.20


def _key(pair_id: str) -> str:
    return hashlib.sha256(f"{SPLIT_SEED}:{pair_id}".encode()).hexdigest()


def assign_held_out(questions: list[dict], fraction: float = HELD_OUT_FRACTION) -> list[dict]:
    by_cat: dict[str, dict[str, list[dict]]] = {}
    for q in questions:
        pair = q.get("pair_id") or q["id"]
        by_cat.setdefault(q["category"], {}).setdefault(pair, []).append(q)
    for pairs in by_cat.values():
        n = sum(len(g) for g in pairs.values())
        target = max(1, round(fraction * n))
        held = 0
        chosen: set[str] = set()
        for pair in sorted(pairs, key=_key):
            size = len(pairs[pair])
            if held == 0 or held + size <= target:
                chosen.add(pair)
                held += size
            if held >= target:
                break
        for pair, group in pairs.items():
            for q in group:
                q["held_out"] = pair in chosen
    return questions

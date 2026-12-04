"""Deterministic held-out split (20 %), stratified by category.

Within each category, questions are sorted by sha256(SPLIT_SEED + id) and the first
round(20 % x n) are held out (at least one per category). Adding a question to another
category never moves an existing one; adding one to the same category moves at most
one. Held-out questions are never used while tuning the agent.
"""

from __future__ import annotations

import hashlib

SPLIT_SEED = "l6b-2026-12"
HELD_OUT_FRACTION = 0.20


def _key(question_id: str) -> str:
    return hashlib.sha256(f"{SPLIT_SEED}:{question_id}".encode()).hexdigest()


def assign_held_out(questions: list[dict], fraction: float = HELD_OUT_FRACTION) -> list[dict]:
    by_cat: dict[str, list[dict]] = {}
    for q in questions:
        by_cat.setdefault(q["category"], []).append(q)
    for group in by_cat.values():
        k = max(1, round(fraction * len(group)))
        chosen = {q["id"] for q in sorted(group, key=lambda q: _key(q["id"]))[:k]}
        for q in group:
            q["held_out"] = q["id"] in chosen
    return questions

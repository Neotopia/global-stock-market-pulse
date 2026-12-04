"""Answer faithfulness: numbers quoted in the answer must match the tool results.

Rules:
- Numbers are read with FR and EN formats: "1 234,5", "1,234.5", "0.85", "12,3 %",
  "-4.2%". A number followed by % is also compared as a fraction (12.3 % -> 0.123).
- A quoted number is supported if some numeric value v in the result rows, or 100 x v,
  rounds to it at the precision shown (half a unit of the last shown digit, plus a
  relative 1e-9). Example: 0.8473 supports "0.85", "0,847" and "84.7 %".
- Ignored: years (1900-2100 written as integers), integers that also appear in the
  question ("5 actions", "3 ans"), list markers ("1.", "2)") and window words
  ("3 ans", "3-year", "1y"), since they come from the question, not from the data.
- A run is faithful when every remaining number is supported. An answer with no
  number is faithful (nothing to contradict); `n_numbers` reports it.
"""

from __future__ import annotations

import math
import re

_NUM = re.compile(
    r"(?<![\w.,])([-+−]?)(\d{1,3}(?:[   ]\d{3})+|\d{1,3}(?:,\d{3})+(?=\.\d)|\d+)([.,]\d+)?(?![\w])\s*(%)?"
)
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s")
_WINDOW = re.compile(r"\b\d+\s*(?:ans?|years?|-year|y|m|mois|months?)\b", re.I)


def extract_numbers(text: str) -> list[dict]:
    """Return [{value, decimals, percent, raw}] for each number in the text."""
    text = _LIST_MARKER.sub(" ", text)
    text = _WINDOW.sub(" ", text)
    out = []
    for m in _NUM.finditer(text):
        sign, int_part, frac, pct = m.group(1), m.group(2), m.group(3), m.group(4)
        int_digits = re.sub(r"[   ,]", "", int_part)
        decimals = len(frac) - 1 if frac else 0
        number = float(int_digits + ("." + frac[1:] if frac else ""))
        if sign in ("-", "−"):
            number = -number
        out.append({"value": number, "decimals": decimals, "percent": bool(pct), "raw": m.group(0).strip()})
    return out


def _row_values(rows: list[dict]) -> list[float]:
    vals = []
    for row in rows:
        for v in row.values():
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)) and math.isfinite(v):
                vals.append(float(v))
            elif isinstance(v, str):
                try:
                    f = float(v)
                except ValueError:
                    continue
                if math.isfinite(f):
                    vals.append(f)
    return vals


def _supported(num: dict, values: list[float]) -> bool:
    tol = 0.5 * 10 ** (-num["decimals"]) + 1e-9
    for v in values:
        candidates = (v * 100,) if num["percent"] else (v, v * 100)
        for c in candidates:
            if abs(c - num["value"]) <= tol + 1e-9 * abs(c):
                return True
    return False


def _ignored(num: dict, question_ints: set[int]) -> bool:
    if num["decimals"] == 0 and not num["percent"]:
        n = int(abs(num["value"]))
        if 1900 <= n <= 2100 or n in question_ints:
            return True
    return False


def check_faithfulness(answer: str, rows: list[dict], question: str = "") -> dict:
    question_ints = {int(n["value"]) for n in extract_numbers(question) if n["decimals"] == 0}
    values = _row_values(rows)
    checked, unsupported = [], []
    for num in extract_numbers(answer or ""):
        if _ignored(num, question_ints):
            continue
        checked.append(num["raw"])
        if not _supported(num, values):
            unsupported.append(num["raw"])
    return {
        "faithful": not unsupported,
        "n_numbers": len(checked),
        "unsupported": unsupported,
        "score": (1 - len(unsupported) / len(checked)) if checked else 1.0,
    }

"""Answer faithfulness: numbers quoted in the answer must match the tool results.

Rules:
- Numbers are read with FR and EN formats: "1 234,5", "1,234.5", "0.85", "12,3 %",
  "-4.2%". A number followed by % is also compared as a fraction (12.3 % -> 0.123).
- A quoted number is supported if some numeric value v in the result rows, or 100 x v,
  rounds to it at the precision shown (half a unit of the last shown digit, plus a
  relative 1e-9). Example: 0.8473 supports "0.85", "0,847" and "84.7 %".
- Values are compared in absolute value: the answer's words carry the sign ("fell
  15.96 %" for -0.1596, a drawdown shown as "-24.76 %" or "24.76 %").
- A number followed by a scale word (k, thousand, M, million(s), Md, milliard(s), bn,
  billion, also "M€") is also compared divided by its scale: "€60.58 million" is
  supported by 60576377.32.
- Ignored, since they label the answer and do not come from the data:
  - years (1900-2100 written as integers) and integers that also appear in the question
    ("5 actions", "3 ans");
  - dates: ISO "2026-11-30", "30/11/2026", "30 Nov 2026", "30 novembre 2026",
    "November 30, 2026", "Nov 2026";
  - index names: STOXX 600, EURO STOXX 50, S&P 500, Nasdaq-100, CAC 40, DAX 40, FTSE 100,
    FTSE MIB, IBEX 35, AEX 25, SMI 20, OMX 30...;
  - window phrases: "3 ans", "3-year", "1y", "12 derniers mois", "3 dernières années",
    "last 12 months", "past 3 years";
  - list markers ("1.", "2)") and rank cells of a table (a row starting "| 3 |");
  - an integer equal to the number of result rows ("the 10 stocks", "top 5");
  - a risk-free rate of 0 % offered as an option ("taux sans risque de 0 %",
    "0% risk-free rate", "uses 0% instead"), and any bare "0 %" (a reference point,
    "closest to 0%": a data value is shown with decimals);
  - illustrations: "for every €100 of revenue", "pour 100 € de chiffre d'affaires",
    "/ 100" in a formula;
  - counts of observations: "12 monthly returns", "12 rendements mensuels", "12 données",
    and "1 or 5 years".
- A run is faithful when every remaining number is supported. An answer with no
  number is faithful (nothing to contradict); `n_numbers` reports it.
"""

from __future__ import annotations

import math
import re

_NUM = re.compile(
    r"(?<![\w.,])([-+−]?)(\d{1,3}(?:[   ]\d{3})+|\d{1,3}(?:,\d{3})+(?=\.\d)|\d{1,3}(?:,\d{3}){2,}(?!\d|\.\d)|\d+)([.,]\d+)?(?![\w])\s*(%)?"
)
_LIST_MARKER = re.compile(r"(?m)^\s*\d+[.)]\s")
_RANK_CELL = re.compile(r"(?m)^(\s*\|\s*)(?:\*\*)?\d{1,3}(?:\*\*)?(?=\s*\|)")
_WINDOW = re.compile(
    r"\b(?:last|past|previous)\s+\d+\s+(?:months?|years?)\b"
    r"|(?<![\d.,])\d+\s+(?:derni[eè]re?s?|pr[ée]c[ée]dente?s?)\s+(?:mois|ann[ée]es|ans)\b"
    r"|(?<![\d.,])\d+\s*(?:,|or|ou|and|et|/)\s*(?=\d+\s*(?:ans?|ann[ée]es?|years?|-year)\b)"
    r"|(?<![\d.,])\d+\s+(?:monthly returns|monthly data points|data points|observations|rendements mensuels"
    r"|performances mensuelles|donn[ée]es mensuelles|points de donn[ée]es|donn[ée]es)\b"
    r"|(?<![\d.,])\d+\s*(?:ans?|ann[ée]es?|years?|-year|(?-i:y|m)|mois|months?|days?|jours?|sessions?|s[ée]ances?)\b",
    re.I,
)
_MONTHS = (
    r"jan(?:v(?:ier|\.)?|uary|\.)?|f[ée]v(?:rier|\.)?|feb(?:ruary|\.)?|mars|mar(?:ch|\.)?|avr(?:il|\.)?|apr(?:il|\.)?"
    r"|mai|may|juin|june?|juil(?:let|\.)?|july?|ao[uû]t|aug(?:ust|\.)?|sept?(?:embre|ember|\.)?"
    r"|oct(?:obre|ober|\.)?|nov(?:embre|ember|\.)?|d[ée]c(?:embre|\.)?|dec(?:ember|\.)?"
)
_DATE = re.compile(
    r"\b(?:19|20)\d\d-\d\d-\d\d\b"
    r"|\b\d{1,2}[/.]\d{1,2}[/.](?:19|20)\d\d\b"
    rf"|\b\d{{1,2}}(?:er|st|nd|rd|th)?\s+(?:{_MONTHS})\s+(?:19|20)\d\d\b"
    rf"|\b(?:{_MONTHS})\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+(?:19|20)\d\d\b"
    rf"|\b(?:{_MONTHS})\s+(?:19|20)\d\d\b",
    re.I,
)
_INDEX = re.compile(
    r"\b(?:euro\s*)?stoxx\s*(?:europe\s*)?\d+|s\s*&\s*p\s*\d+|\bnasdaq[\s-]*\d+|\bcac\s*\d+|\bdax\s*\d+"
    r"|\bftse\s*(?:mib|\d+)|\bibex\s*\d+|\baex\s*\d+|\bsmi\s*\d+|\bomx\w*\s*\d+|\bmdax\s*\d+|\bsbf\s*\d+",
    re.I,
)
_RF0 = re.compile(
    r"(?:risk[- ]free(?: rate)?|taux sans risque)\s+(?:of|at|de|à|a|=)?\s*0\s*%"
    r"|\b0\s*%\s+(?:risk[- ]free|taux sans risque|instead|à la place)",
    re.I,
)
# Illustrations, not values: "for every €100 of revenue", "pour 100 € de chiffre
# d'affaires", a "/ 100" in a formula, and a bare "0 %" used as a reference point.
_ILLUSTRATION = re.compile(
    r"(?:for every|per|for each|pour|sur|of every)\s+(?:€\s*)?100\s*(?:€|euros?)?(?!\s*%)"
    r"|/\s*100\b"
    r"|(?<![\d.,])0\s*%",
    re.I,
)
_SCALE = re.compile(
    r"\s*(?:€\s*)?(k|thousand|mille|millions?|mn|m|mds?|milliards?|bn|billions?|b)(?![\w])", re.I
)
_SCALES = {"k": 1e3, "thousand": 1e3, "mille": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "millions": 1e6,
           "md": 1e9, "mds": 1e9, "milliard": 1e9, "milliards": 1e9, "bn": 1e9, "b": 1e9, "billion": 1e9,
           "billions": 1e9}


def strip_labels(text: str) -> str:
    """Blank out dates, index names, window phrases, list markers, rank cells and a
    0 % risk-free option: numbers that label the answer, not values from the data."""
    for pattern in (_DATE, _INDEX, _RF0, _ILLUSTRATION, _WINDOW, _LIST_MARKER):
        text = pattern.sub(" ", text)
    return _RANK_CELL.sub(r"\1 ", text)


def extract_numbers(text: str) -> list[dict]:
    """Return [{value, decimals, percent, scale, raw}] for each number in the text."""
    text = strip_labels(text)
    out = []
    for m in _NUM.finditer(text):
        sign, int_part, frac, pct = m.group(1), m.group(2), m.group(3), m.group(4)
        scale = 1.0
        if not pct:
            sm = _SCALE.match(text, m.end())
            if sm:
                scale = _SCALES[sm.group(1).lower()]
        int_digits = re.sub(r"[   ,]", "", int_part)
        decimals = len(frac) - 1 if frac else 0
        number = float(int_digits + ("." + frac[1:] if frac else ""))
        if sign in ("-", "−"):
            number = -number
        out.append({"value": number, "decimals": decimals, "percent": bool(pct), "scale": scale,
                    "raw": m.group(0).strip()})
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
    target = abs(num["value"])
    scale = num.get("scale", 1.0)
    for v in values:
        v = abs(v)
        if num["percent"]:
            candidates = (v * 100,)
        elif scale != 1.0:
            candidates = (v, v * 100, v / scale)
        else:
            candidates = (v, v * 100)
        for c in candidates:
            if abs(c - target) <= tol + 1e-9 * abs(c):
                return True
    return False


def _ignored(num: dict, question_ints: set[int], n_rows: int = 0) -> bool:
    if num["decimals"] == 0 and not num["percent"] and num.get("scale", 1.0) == 1.0:
        n = int(abs(num["value"]))
        if 1900 <= n <= 2100 or n in question_ints or (n_rows and n == n_rows):
            return True
    return False


def check_faithfulness(answer: str, rows: list[dict], question: str = "",
                       messages: list[str] | None = None) -> dict:
    """`messages`: the tool's own messages ("2 row(s) ... were left out"): their numbers
    are tool output, so an answer may quote them."""
    question_ints = {int(n["value"]) for n in extract_numbers(question) if n["decimals"] == 0}
    values = _row_values(rows) + [n["value"] for m in (messages or []) for n in extract_numbers(m)]
    checked, unsupported = [], []
    for num in extract_numbers(answer or ""):
        if _ignored(num, question_ints, len(rows)):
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

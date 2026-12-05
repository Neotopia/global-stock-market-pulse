"""Company names as users type them: tickers, names, short names, misspellings.

`resolve(text, assets)` compares the text with the universe's tickers and names (and
the alias seed mcp_server/aliases.csv), case- and accent-insensitive:

- one confident match -> status "match", the ticker and the resolved name;
- several plausible matches -> status "ambiguous" with the candidates, for ask_user;
- nothing close enough -> status "none" with the closest names.
"""

from __future__ import annotations

import csv
import difflib
import functools
import re
import unicodedata
from pathlib import Path

from mcp_server.sanitize import leaks

ALIASES = Path(__file__).resolve().parent / "aliases.csv"

# Legal forms and filler words dropped before comparing names.
STOPWORDS = {
    "sa", "se", "ag", "nv", "plc", "spa", "ab", "asa", "as", "oyj", "bv", "n", "group", "groupe",
    "holding", "holdings", "the", "et", "and", "cie", "co", "ltd", "inc", "société", "societe",
    "anonyme", "pour", "non", "voting", "pref", "ucits", "etf", "acc", "dist", "eur",
}
CONFIDENT = 0.82  # similarity above which a single best candidate is accepted
PLAUSIBLE = 0.72  # similarity above which a candidate is offered
MARGIN = 0.08  # the best must beat the second by this much to be confident
MAX_CANDIDATES = 6  # ask_user takes 2 to 6 options


def fold(text: str) -> str:
    """Lower case, no accents, no punctuation, single spaces."""
    text = unicodedata.normalize("NFKD", str(text).casefold())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[’'`.\-_/&,()]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def core(name: str) -> str:
    """Folded name without legal forms: 'AIRBUS GROUP' -> 'airbus'."""
    words = [w for w in fold(name).split() if w not in STOPWORDS]
    return " ".join(words) or fold(name)


@functools.lru_cache(maxsize=1)
def aliases() -> dict[str, str]:
    """Folded alias -> ticker, from aliases.csv (alias,ticker)."""
    with ALIASES.open(encoding="utf-8") as fh:
        return {fold(r["alias"]): r["ticker"].strip() for r in csv.DictReader(fh) if r.get("alias")}


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _candidate(ticker: str, names: dict[str, str]) -> dict:
    return {"ticker": ticker, "name": names.get(ticker) or ticker}


def resolve(text: str, assets: list[dict]) -> dict:
    names = {a["ticker"]: a.get("name") or a["ticker"] for a in assets if a.get("ticker")}
    raw = str(text).strip()
    q = fold(raw)
    qc = core(raw)
    out = {"query": raw}
    if not q or leaks(raw):  # empty, or an infrastructure string: never matched to a company
        return {**out, "status": "none", "close": []}

    # 1. Exact ticker, with or without the exchange suffix (AIR.PA, air.pa, AIR).
    by_ticker = {t.upper(): t for t in names}
    if raw.upper() in by_ticker:
        return {**out, "status": "match", "how": "ticker", **_candidate(by_ticker[raw.upper()], names)}
    # A short name can be both a ticker stem and an alias or name of another asset
    # ("ING": ING.WA vs ING Groep INGA.AS): then it is ambiguous, the alias (the main
    # STOXX 600 listing) first, so the agent asks with ask_user.
    stem = [t for t in names if t.split(".")[0].upper() == raw.upper()]
    alias = aliases().get(q) or aliases().get(qc)
    if stem:
        named = [t for t, n in names.items() if fold(n) == q or core(n) == qc]
        ordered = list(dict.fromkeys(([alias] if alias in names else []) + named + sorted(stem)))
        if len(ordered) == 1:
            return {**out, "status": "match", "how": "ticker", **_candidate(ordered[0], names)}
        if len(stem) == 1 or alias in names or named:
            return {**out, "status": "ambiguous",
                    "candidates": [_candidate(t, names) for t in ordered[:MAX_CANDIDATES]]}

    # 2. Alias seed (common short names: Total, LVMH, L'Oréal...).
    if alias in names:
        return {**out, "status": "match", "how": "alias", **_candidate(alias, names)}

    # 3. Exact name, folded or without legal forms.
    exact = [t for t, n in names.items() if fold(n) == q or core(n) == qc]
    if len(exact) == 1:
        return {**out, "status": "match", "how": "name", **_candidate(exact[0], names)}

    # 4. Every word of the query starts a word of the name ("deutsche" -> 3 banks...).
    q_words = qc.split()
    contains = [t for t, n in names.items()
                if q_words and all(any(w.startswith(x) for w in core(n).split()) for x in q_words)]
    if len(contains) == 1:
        return {**out, "status": "match", "how": "name", **_candidate(contains[0], names)}

    # 5. Fuzzy similarity on names (without legal forms) and aliases.
    scores: dict[str, float] = {}
    for t, n in names.items():
        c = core(n)
        s = max(_ratio(qc, c), _ratio(q.replace(" ", ""), c.replace(" ", "")))
        first = c.split()[0] if c.split() else c
        s = max(s, _ratio(qc, first) - 0.02)  # "schnieder" vs "schneider electric"
        scores[t] = s
    for a, t in aliases().items():
        if t in names:
            scores[t] = max(scores.get(t, 0), _ratio(qc, a), _ratio(q.replace(" ", ""), a.replace(" ", "")))
    for t in contains:
        scores[t] = max(scores.get(t, 0), PLAUSIBLE)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    plausible = [(t, s) for t, s in ranked if s >= PLAUSIBLE]
    if plausible:
        best_t, best_s = plausible[0]
        second = plausible[1][1] if len(plausible) > 1 else 0.0
        if best_s >= CONFIDENT and best_s - second >= MARGIN:
            return {**out, "status": "match", "how": "fuzzy", "score": round(best_s, 2),
                    **_candidate(best_t, names)}
        if len(plausible) > 1:
            return {**out, "status": "ambiguous",
                    "candidates": [_candidate(t, names) for t, _ in plausible[:MAX_CANDIDATES]]}
        # one plausible but not confident candidate: offered as a close name, not used
    close = [_candidate(t, names) for t, s in ranked[:5] if s >= 0.5]
    return {**out, "status": "none", "close": close}


def message(res: dict) -> str:
    """One line the agent can repeat to the user."""
    if res["status"] == "match":
        return f"Resolved {res['query']!r} to {res['name']} ({res['ticker']}). State the resolved name in the answer."
    if res["status"] == "ambiguous":
        opts = "; ".join(f"{c['name']} ({c['ticker']})" for c in res["candidates"])
        return (f"{res['query']!r} matches several assets: {opts}. Ask the user which one with ask_user "
                "(these candidates as options), then query the chosen ticker.")
    close = "; ".join(f"{c['name']} ({c['ticker']})" for c in res["close"])
    return (f"No asset in the universe (STOXX 600 stocks and PEA ETFs) matches {res['query']!r}."
            + (f" Closest names: {close}." if close else "") + " Tell the user, or ask which one they meant.")

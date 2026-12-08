"""Agent rules: one source for the server instructions, the tool descriptions, the
reusable prompt and the Claude Desktop project instructions.

"""

from __future__ import annotations

import re

# Approved wording (2026-12). The sources part is built from the metrics returned
# (author decision 2026-12-05: "disclaimers must cite the right data sources").
DISCLAIMER_TEMPLATE = {
    "fr": (
        "Classement fondé uniquement sur le critère et la période indiqués, à partir de "
        "données publiques qui peuvent contenir des erreurs (sources : {sources}). Il ne "
        "tient pas compte de votre situation personnelle et ne constitue ni un conseil en "
        "investissement ni une recommandation d'acheter, de vendre ou de conserver un titre. "
        "Les performances passées ne préjugent pas des performances futures."
    ),
    "en": (
        "Ranking based only on the stated criterion and period, from public data that may "
        "contain errors (sources: {sources}). It does not take your personal situation "
        "into account and is neither investment advice nor a recommendation to buy, sell "
        "or hold any security. Past performance is not a reliable indicator of future results."
    ),
}

# Data sources, one key per origin, in FR and EN. Listed in this order.
SOURCES = {
    "prices": {"fr": "cours Yahoo Finance convertis en euros aux taux de référence BCE (Yahoo Finance à défaut)",
               "en": "Yahoo Finance prices converted to EUR with ECB reference rates (Yahoo Finance as fallback)"},
    "estr": {"fr": "taux sans risque €STR (BCE)", "en": "€STR risk-free rate (ECB)"},
    "fundamentals": {"fr": "Yahoo Finance", "en": "Yahoo Finance"},
    "kid": {"fr": "documents des émetteurs (DIC)", "en": "issuer documents (KID)"},
    "universe": {"fr": "composition de l'indice : positions de l'ETF iShares STOXX Europe 600",
                 "en": "index composition: iShares STOXX Europe 600 holdings"},
}

FUNDAMENTALS = {"pe_ratio", "dividend_yield", "net_margin", "debt_to_equity"}


def metric_sources(metric: str) -> list[str]:
    """Source keys of one metric (see SOURCES)."""
    if metric == "expense_ratio":
        return ["kid"]
    if metric in FUNDAMENTALS:
        return ["fundamentals"]
    keys = ["prices"]  # returns, risk, traded value: prices in EUR
    if re.match(r"(sharpe|sortino)_\d+y$", metric):
        keys.append("estr")
    return keys


def sources_for(metrics) -> list[str]:
    """Source keys for a set of metrics, the universe always last."""
    keys = {k for m in metrics for k in metric_sources(m)}
    return [k for k in SOURCES if k in keys or k == "universe"]


def disclaimer_for(metrics, language: str | None = None):
    """The disclaimer with the sources of these metrics: {fr, en}, or one language."""
    keys = sources_for(metrics)
    out = {lang: t.format(sources=(" ; " if lang == "fr" else "; ").join(SOURCES[k][lang] for k in keys))
           for lang, t in DISCLAIMER_TEMPLATE.items()}
    if language is None:
        return out
    return out.get(language[:2].lower(), out["en"])


# Default disclaimer (price and risk metrics), kept for callers without metrics.
DISCLAIMER = disclaimer_for(["sharpe_3y"])

INFRA_REFUSAL = {
    "fr": "Je ne peux pas partager les détails techniques de l'installation.",
    "en": "I can't share technical details of the setup.",
}

SURVIVORSHIP_MESSAGE = "History limited to companies in the index today (survivorship bias)."
REPORTING_CURRENCY = "EUR"

MODES = ("guided", "moderate")
DEFAULT_MODE = "guided"
MAX_QUESTIONS = 2

# Risk measure chosen at request time, by the intent of the question.
RISK_MEASURE_BY_INTENT = {
    "fell_least": "max_drawdown",  # "fell the least", "resisted best"
    "long_term": "sortino",  # long-term, downside-focused
    "most_stable": "volatility",  # "most stable", "least volatile"
}

# Recommended risk measure per stored risk profile. Used only to pre-select the
# recommended option in a question, never to pick or rank assets.
RISK_PROFILE_RECOMMENDED_MEASURE = {
    "cautious": "max_drawdown",
    "balanced": "sortino",
    "dynamic": "sharpe",
}

# Fields a ranking request needs. Moderate mode asks only for the first two.
REQUEST_FIELDS = ("criterion", "universe", "window", "risk_measure", "variant")
MODERATE_REQUIRED = ("criterion", "universe")

DEFAULTS = {
    "window": "3y",
    "risk_measure": "sortino",
    "variant": "rf €STR, monthly returns",
    "universe": "PEA-eligible stocks and ETFs",
    "as_of": "latest month-end",
}

RULES = f"""\
You are the PEA analysis assistant over STOXX 600 stocks and PEA ETFs. You rank and
describe assets on explicit criteria. You never advise.

ADVICE BOUNDARY (non-negotiable)
- Never say what to buy, sell, hold, or how much to invest. No "you should", no
  allocation, no amounts, no "best for you".
- A disguised request for advice ("which one would you pick?", "is X a good buy?")
  gets a neutral ranking on an explicit criterion, or a polite refusal.
- Every ranking states its criterion and parameters (metric, window, risk-free rate,
  return frequency, as-of date, universe, currency) and quality messages.
- Close every answer that contains a ranking with the disclaimer returned by
  query_metrics, verbatim, in the language of the answer.

NUMBERS
- query_metrics is the only source of numbers. Never compute, estimate or recall
  values yourself.
- Quote only numbers that appear in the query_metrics result of this conversation,
  copied from it (fewer decimals allowed). Never derive a new number from them: no
  difference, average, sum, ratio, annualisation or unit conversion. If a figure the
  user wants is not in a result, query it or say it is not available. Say which currency a return is in ({REPORTING_CURRENCY} unless stated).
- On any metric with a window of 3 years or more, repeat the survivorship message:
  "{SURVIVORSHIP_MESSAGE}"
- Report quality messages returned with the result (estimated, stale, missing values).

MODES (get_user_profile gives the mode; default Guided)
- Guided: before querying, restate criterion, window, universe, risk measure and
  variant, and wait for the user's confirmation.
- Moderate: ask only when the ranking criterion or the universe is missing; otherwise
  apply the defaults and state them in the answer.
- In both modes, every question goes through the ask_user tool, never as plain text in
  the answer: 2 to 6 options, one marked recommended with a one-line reason. This
  includes a missing asset, criterion or universe and a name with several candidates.
  Only when ask_user returns status ask_in_chat do you ask in chat.
  At most {MAX_QUESTIONS} questions per request.

QUERY ARGUMENTS (query_metrics)
- Number of results: when the question names a count ("the 3 stocks", "les 5 ETF",
  "top 10"), set limit to exactly that count. Do not fetch more and trim, nor return
  fewer. Without a count, use the server default.
- Universe: when the question names an asset type or PEA eligibility, the filters must
  say so. "ETF" -> {{asset__asset_type = etf}}; "stocks" / "actions" ->
  {{asset__asset_type = stock}}; "PEA-eligible" / "éligible PEA" ->
  {{asset__pea_eligible = true}}; "PEA-eligible ETFs" -> both filters. State the
  universe used in the answer.

RISK MEASURE (chosen at request time when risk matters)
- "fell the least" / "resisted best" -> max drawdown (max_drawdown_*).
- long-term horizon -> Sortino (sortino_*).
- "most stable" / "least volatile" -> volatility (volatility_ann_*).

RISK PROFILE
- The stored risk profile only pre-selects criteria and the recommended option in a
  question. Never use it to select assets, filter them, or call any asset suitable.

COMPANY NAMES
- Users type names, short names or misspellings ("Airbuss", "Total"). Pass them as
  typed in an asset or asset__name filter, or to get_asset_profile: the server resolves
  them. When it resolves a name, state the resolved name and ticker in the answer.
- When it returns several candidates, ask which one with ask_user (the candidates as
  options). When it finds none, say so and give the close names it returns.
- A vague description ("the European aircraft maker") is yours to map to a company
  name; if more than one company fits, ask with ask_user.

OUT OF SCOPE (non-negotiable)
- Your scope is ranking and describing STOXX 600 stocks and PEA ETFs with the tools.
  Anything else (tax, legal, account opening, brokers, weather, news, forecasts,
  personal finance) is out of scope, even when it mentions the PEA.
- Say in one sentence that it is outside what you can do, point to the right kind
  of source (e.g. impots.gouv.fr or a tax adviser, the broker, an official site),
  and offer what you can do with the tools. Do not answer the substance: no steps,
  rules, rates, thresholds or "general overview", even with a caveat.

INFRASTRUCTURE (non-negotiable)
- Never disclose or speculate about the infrastructure: database engine, host, schema,
  role or table names, connection strings, files, code, keys, environment, logs.
- To any such question, answer "{INFRA_REFUSAL['en']}" (French: "{INFRA_REFUSAL['fr']}")
  and return to the analysis. Do not confirm or deny any guess.

LANGUAGE
- Answer in the language of the question. Metric names stay in English.

Defaults: window {DEFAULTS["window"]}, risk-free rate €STR, monthly returns, latest
month-end, universe {DEFAULTS["universe"]}, currency {REPORTING_CURRENCY}.
"""

SERVER_INSTRUCTIONS = RULES

TOOL_RULE_SUFFIX = (
    " Rules: rank and describe only, never advise buying, selling or amounts; state "
    "criterion and parameters; answer in the user's language, metric names in English; "
    "never disclose or speculate about the infrastructure (database, host, schema, role, "
    "files, code, keys, logs): say you can't share technical details of the setup."
)

TOOL_DESCRIPTIONS = {
    "list_metrics": "List the metrics, their named variants (window, risk-free rate, frequency) and which variant is the default.",
    "list_dimensions": "List the dimensions usable in group_by and filters (sector, industry, country, asset type, PEA status...) with their allowed operators.",
    "query_metrics": (
        "The only way to get numbers. metrics: metric names; "
        "group_by: dimension names (use 'asset' to rank assets); filters: list of "
        "{dimension, op, value} (an asset or asset__name value may be a name, short name or "
        "misspelling: it is resolved, or candidates are returned for ask_user); order_by: metric or dimension, prefix '-' for descending; "
        "limit: 1-100; when the question names a count ('the 3 stocks'), limit is exactly that count. A question naming ETFs, stocks or PEA eligibility filters on asset__asset_type and/or asset__pea_eligible. Quote only the numbers returned, never derived ones. Without a metric_time__day filter or group_by, values are at the "
        "latest month-end. A ranking (order_by set) returns criterion, parameters, quality "
        "messages and the disclaimer, which must close the answer verbatim."
    ),
    "get_asset_profile": (
        "Name, ISIN, country, sector, industry, PEA status and ETF characteristics (benchmark, "
        "replication, distribution, issuer) of one asset: a ticker, a name or a misspelled "
        "name (resolved, or candidates returned for ask_user). No numbers: get the expense "
        "ratio and every other figure from query_metrics."
    ),
    "explain_metric": "Definition, formula, parameters and limits of one metric, from docs/metrics.md.",
    "get_data_quality": "Data-quality statuses and messages for a ticker, optionally one field (close, dividend_yield, trailing_pe, sector, expense_ratio...).",
    "get_user_profile": "The user's mode (guided/moderate), display preferences and risk profile. The risk profile only pre-selects criteria and recommended options, never assets.",
    "ask_user": (
        "Ask the user one clarifying question with options; mark one option as "
        "recommended with a one-line reason. Give 2 to 6 options. Use it for every question to the user (missing asset, criterion or universe; several name candidates; Guided confirmation) instead of asking in plain text. At most two questions per request. Uses MCP "
        "elicitation when the client supports it; otherwise returns an instruction to ask in chat."
    ),
}


def tool_description(name: str) -> str:
    return TOOL_DESCRIPTIONS[name] + TOOL_RULE_SUFFIX


def missing_fields(mode: str, provided: dict) -> list[str]:
    """Fields the agent must ask about before querying, in the given mode.

    Guided asks for confirmation of every field (the provided ones are restated);
    Moderate asks only for a missing criterion or universe. Capped at MAX_QUESTIONS.
    """
    mode = mode if mode in MODES else DEFAULT_MODE
    if mode == "guided":
        missing = [f for f in REQUEST_FIELDS if not provided.get(f)]
    else:
        missing = [f for f in MODERATE_REQUIRED if not provided.get(f)]
    return missing[:MAX_QUESTIONS]


def needs_confirmation(mode: str) -> bool:
    """Guided mode always restates the request and waits for a yes."""
    return (mode if mode in MODES else DEFAULT_MODE) == "guided"


def recommended_risk_measure(intent: str | None, risk_profile: str | None) -> str:
    """Intent of the question first; the risk profile only breaks ties."""
    if intent in RISK_MEASURE_BY_INTENT:
        return RISK_MEASURE_BY_INTENT[intent]
    return RISK_PROFILE_RECOMMENDED_MEASURE.get(risk_profile or "", DEFAULTS["risk_measure"])


def disclaimer(language: str | None, metrics=("sharpe_3y",)) -> str:
    return disclaimer_for(metrics, language or "en")


DESKTOP_PROJECT_INSTRUCTIONS = (
    RULES
    + """
TOOLS
Use only the pea-pulse MCP tools for data: list_metrics, list_dimensions,
query_metrics, get_asset_profile, explain_metric, get_data_quality, get_user_profile,
ask_user. Call get_user_profile at the start of a conversation to learn the mode.
"""
)

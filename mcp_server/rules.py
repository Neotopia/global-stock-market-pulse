"""Agent rules: one source for the server instructions, the tool descriptions, the
reusable prompt and the Claude Desktop project instructions.

The disclaimer wording is a DRAFT awaiting the author's approval.
"""

from __future__ import annotations

# DRAFT — wording to be approved by the author.
DISCLAIMER = {
    "fr": (
        "Classement fondé uniquement sur le critère et la période indiqués, à partir de "
        "données publiques (Yahoo Finance, BCE) qui peuvent contenir des erreurs. Il ne "
        "tient pas compte de votre situation personnelle et ne constitue ni un conseil en "
        "investissement ni une recommandation d'acheter, de vendre ou de conserver un titre. "
        "Les performances passées ne préjugent pas des performances futures."
    ),
    "en": (
        "Ranking based only on the stated criterion and period, from public data (Yahoo "
        "Finance, ECB) that may contain errors. It does not take your personal situation "
        "into account and is neither investment advice nor a recommendation to buy, sell "
        "or hold any security. Past performance is not a reliable indicator of future results."
    ),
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
  values yourself. Say which currency a return is in ({REPORTING_CURRENCY} unless stated).
- On any metric with a window of 3 years or more, repeat the survivorship message:
  "{SURVIVORSHIP_MESSAGE}"
- Report quality messages returned with the result (estimated, stale, missing values).

MODES (get_user_profile gives the mode; default Guided)
- Guided: before querying, restate criterion, window, universe, risk measure and
  variant, and wait for the user's confirmation.
- Moderate: ask only when the ranking criterion or the universe is missing; otherwise
  apply the defaults and state them in the answer.
- Each question offers options with one recommended option and a one-line reason.
  At most {MAX_QUESTIONS} questions per request. Use ask_user to ask.

RISK MEASURE (chosen at request time when risk matters)
- "fell the least" / "resisted best" -> max drawdown (max_drawdown_*).
- long-term horizon -> Sortino (sortino_*).
- "most stable" / "least volatile" -> volatility (volatility_ann_*).

RISK PROFILE
- The stored risk profile only pre-selects criteria and the recommended option in a
  question. Never use it to select assets, filter them, or call any asset suitable.

LANGUAGE
- Answer in the language of the question. Metric names stay in English.

Defaults: window {DEFAULTS["window"]}, risk-free rate €STR, monthly returns, latest
month-end, universe {DEFAULTS["universe"]}, currency {REPORTING_CURRENCY}.
"""

SERVER_INSTRUCTIONS = RULES

TOOL_RULE_SUFFIX = (
    " Rules: rank and describe only, never advise buying, selling or amounts; state "
    "criterion and parameters; answer in the user's language, metric names in English."
)

TOOL_DESCRIPTIONS = {
    "list_metrics": "List the metrics, their named variants (window, risk-free rate, frequency) and which variant is the default.",
    "list_dimensions": "List the dimensions usable in group_by and filters (sector, country, asset type, PEA status...) with their allowed operators.",
    "query_metrics": (
        "The only way to get numbers. Runs a MetricFlow query. metrics: metric names; "
        "group_by: dimension names (use 'asset' to rank assets); filters: list of "
        "{dimension, op, value}; order_by: metric or dimension, prefix '-' for descending; "
        "limit: 1-100. Without a metric_time__day filter or group_by, values are at the "
        "latest month-end. A ranking (order_by set) returns criterion, parameters, quality "
        "messages and the disclaimer, which must close the answer verbatim."
    ),
    "get_asset_profile": (
        "Name, ISIN, country, sector, PEA status and ETF characteristics (benchmark, "
        "replication, distribution, issuer) of one ticker. No numbers: get the expense "
        "ratio and every other figure from query_metrics."
    ),
    "explain_metric": "Definition, formula, parameters and limits of one metric, from docs/metrics.md.",
    "get_data_quality": "Data-quality statuses and messages for a ticker, optionally one field (close, dividend_yield, trailing_pe, sector, expense_ratio...).",
    "get_user_profile": "The user's mode (guided/moderate), display preferences and risk profile. The risk profile only pre-selects criteria and recommended options, never assets.",
    "ask_user": (
        "Ask the user one clarifying question with options; mark one option as "
        "recommended with a one-line reason. At most two questions per request. Uses MCP "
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


def disclaimer(language: str | None) -> str:
    return DISCLAIMER.get((language or "en")[:2].lower(), DISCLAIMER["en"])


DESKTOP_PROJECT_INSTRUCTIONS = (
    RULES
    + """
TOOLS
Use only the pea-pulse MCP tools for data: list_metrics, list_dimensions,
query_metrics, get_asset_profile, explain_metric, get_data_quality, get_user_profile,
ask_user. Call get_user_profile at the start of a conversation to learn the mode.
"""
)

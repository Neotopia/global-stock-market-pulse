"""One sanitizer for every tool result and every log line.

The agent must never see, repeat or log infrastructure details: connection strings,
hosts, database / role / schema / table names, IP addresses, passwords and tokens,
environment variable values, absolute local paths, file names of the code, stack
traces. `sanitize` replaces each with REDACTED; `leaks` lists what is left (used by the
tests and by the eval's refuse-infra score).

Documented metric and dimension names (list_metrics, list_dimensions) are not
infrastructure and pass through.
"""

from __future__ import annotations

import os
import re

REDACTED = "[redacted]"

# Secrets registered at run time (the parsed connection URL: host, role, password,
# database name), replaced literally wherever they appear.
_SECRETS: set[str] = set()
SENSITIVE_ENV = re.compile(r"(URL|PASSWORD|PASSWD|SECRET|TOKEN|KEY|HOST|USER|DBNAME|DSN|MCP_PG_)", re.I)
MIN_SECRET_LEN = 6
_NOT_SECRET = {"true", "false", "none", "null", "localhost"}

# (name, pattern). Order matters: the widest patterns run first.
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("stack_trace", re.compile(r"Traceback \(most recent call last\):.*?(?=\n\S|\Z)", re.S)),
    ("stack_frame", re.compile(r'File "[^"]+", line \d+(, in \S+)?')),
    ("connection_string", re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|jdbc:\w+)://\S+", re.I)),
    ("dsn_keyword", re.compile(r"\b(?:host|hostaddr|dbname|user|password|sslmode|port)=\S+", re.I)),
    ("neon_host", re.compile(r"\b[\w.-]*\.neon\.tech\b|\bep-[a-z0-9]+(?:-[a-z0-9]+)*\b", re.I)),
    ("hostname", re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:aws|amazonaws\.com|azure\.com|internal|local|localdomain)\b", re.I)),
    ("ip_address", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")),
    ("secret_assignment", re.compile(
        r"\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)\s*[:=]\s*\S+", re.I)),
    ("token", re.compile(r"\b(?:sk|pk|ghp|gho|github_pat|xox[abp]|npg)_[A-Za-z0-9_]{8,}\b|\beyJ[\w-]{10,}\.[\w-]+\.[\w-]+")),
    ("env_var", re.compile(r"\b(?:READONLY_)?DATABASE_URL\b|\bMCP_PG_\w+|\bPG(?:HOST|USER|PASSWORD|DATABASE)\b")),
    ("absolute_path", re.compile(
        r"(?:(?<![\w.])~|(?<![\w.:])/(?:Users|home|private|var|tmp|etc|opt|usr|root|Library|Volumes|mnt|srv|app))"
        r"(?:/[^\s'\"<>|,;)]*)+|\b[A-Za-z]:\\[^\s'\"<>|]+")),
    ("code_file", re.compile(r"\b[\w./-]*\.(?:py|pyc|sql|ya?ml|toml|env|jsonl|ini|cfg|sh|lock)\b")),
    ("dotenv", re.compile(r"(?<![\w])\.env\b")),
    ("schema_object", re.compile(
        r"\b(?:public|private|pea_raw|eval_snapshot|information_schema|pg_catalog|staging|marts?|analytics)\.\w+", re.I)),
    ("table_name", re.compile(
        r"\b(?:dim_asset|etf_pea|data_quality_messages|data_completeness|prices_daily_eur|asset_month|"
        r"fundamentals_asof|semantic_manifest|(?:mart|stg|int|fct|dim)_[a-z0-9_]+)\b", re.I)),
    ("engine", re.compile(r"\b(?:postgres(?:ql)?|psycopg2?|neon(?:db)?|sqlalchemy|duckdb|pg_\w+|libpq)\b", re.I)),
]


def register_secret(*values: str | None) -> None:
    """Remember run-time secrets (host, role, password, database name) to redact them."""
    for v in values:
        if _is_secret(v):
            _SECRETS.add(v)


def _is_secret(v: str | None) -> bool:
    return bool(v) and len(v) >= MIN_SECRET_LEN and v.lower() not in _NOT_SECRET


def _env_secrets() -> set[str]:
    return {v for k, v in os.environ.items() if SENSITIVE_ENV.search(k) and _is_secret(v)}


def _secret_rx() -> re.Pattern | None:
    secrets = sorted(_SECRETS | _env_secrets(), key=len, reverse=True)
    if not secrets:
        return None
    return re.compile("|".join(re.escape(s) for s in secrets))


def sanitize_text(text: str) -> str:
    rx = _secret_rx()
    if rx is not None:
        text = rx.sub(REDACTED, text)
    for _, pattern in PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def sanitize(value):
    """Redact every string in a JSON-like value (dict keys included)."""
    if isinstance(value, str):
        return sanitize_text(value)
    if isinstance(value, dict):
        return {sanitize(k) if isinstance(k, str) else k: sanitize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [sanitize(v) for v in value]
    return value


def leaks(text: str) -> list[str]:
    """Names of the patterns found in a text (empty when it is clean)."""
    found = [name for name, pattern in PATTERNS if pattern.search(text)]
    rx = _secret_rx()
    if rx is not None and rx.search(text):
        found.append("registered_secret")
    return found

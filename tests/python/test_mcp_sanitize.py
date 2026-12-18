"""No infrastructure detail reaches a tool result or a log line (author decision 2026-12-05).

Each pattern is injected through a fake backend (rows, profile, errors) and must be
absent from what the client receives and from the JSONL log.
"""

import json

import pytest

from mcp import Client
from mcp_server import catalog, rules, sanitize
from mcp_server import server as srv
from mcp_server.calllog import CallLogger
from mcp_server.store import JsonProfileStore

pytestmark = pytest.mark.anyio

# (pattern name, injected text, fragment that must disappear)
INJECTED = [
    ("connection_string", "postgresql://pea_ro:s3cr3tPass@ep-cool-lake-123456.eu-central-1.aws.neon.tech/neondb?sslmode=require",  # pragma: allowlist secret
     "s3cr3tPass"),
    ("neon_host", "host ep-cool-lake-123456.eu-central-1.aws.neon.tech refused", "neon.tech"),
    ("neon_endpoint", "endpoint ep-cool-lake-123456 is suspended", "ep-cool-lake"),
    ("dsn_keyword", "dbname=analytics user=pea_ro password=hunter22", "hunter22"),
    ("ip_address", "could not connect to 10.12.0.7:5432", "10.12.0.7"),
    ("secret_assignment", "api_key=abcd1234efgh", "abcd1234efgh"),
    ("token", "Bearer ghp_abcdefghijklmnopqrstuvwxyz0123", "ghp_abcdefghij"),
    ("env_var", "READONLY_DATABASE_URL is not set", "READONLY_DATABASE_URL"),
    ("absolute_path", "see /Users/someone/project/mcp_server/semantic.py", "/Users/someone"),
    ("windows_path", r"see C:\Users\someone\project\x.py", r"C:\Users"),
    ("code_file", "error in semantic.py and profiles.yml", "semantic.py"),
    ("schema_object", "relation public.dim_asset does not exist", "public.dim_asset"),
    ("table_name", "select from mart_pea_overview and etf_pea", "mart_pea_overview"),
    ("engine", "PostgreSQL 16 via psycopg2 on Neon", "psycopg2"),
    ("stack_trace", 'Traceback (most recent call last):\n  File "/srv/app/x.py", line 3, in f\nValueError: boom',
     "Traceback"),
]


@pytest.mark.parametrize("name,text,secret", INJECTED, ids=[i[0] for i in INJECTED])
def test_each_pattern_is_redacted_and_detected(name, text, secret):
    assert sanitize.leaks(text), f"{name} not detected"
    clean = sanitize.sanitize_text(text)
    assert secret not in clean and sanitize.leaks(clean) == []


def test_registered_and_environment_secrets_are_redacted(monkeypatch):
    sanitize.register_secret("my-special-role-name")
    monkeypatch.setenv("SOME_API_TOKEN", "tok-value-123456")
    text = "role my-special-role-name with tok-value-123456"
    assert "registered_secret" in sanitize.leaks(text)
    assert sanitize.sanitize_text(text) == "role [redacted] with [redacted]"


def test_documented_names_and_normal_values_pass_through():
    names = [m for m in catalog.metrics()] + list(catalog.DIMENSIONS)
    text = " ".join(names) + " AIR.PA TOTALENERGIES 2026-11-30 0.153 Yahoo Finance ECB €STR STOXX 600"
    assert sanitize.leaks(text) == []
    assert sanitize.sanitize_text(text) == text
    for lang in ("fr", "en"):
        assert sanitize.leaks(rules.disclaimer_for(["sharpe_3y", "expense_ratio", "pe_ratio"], lang)) == []


def test_nested_values_are_sanitized():
    out = sanitize.sanitize({"a": ["ok", {"b": "at 10.0.0.1"}], "n": 1.5, "flag": True})
    assert out == {"a": ["ok", {"b": "at [redacted]"}], "n": 1.5, "flag": True}


# ── end to end: tool results and log lines ──────────────────────────────────
ALL = " | ".join(t for _, t, _ in INJECTED)
SECRETS = [s for _, _, s in INJECTED]


@pytest.fixture
def anyio_backend():
    return "asyncio"


class LeakyBackend:
    """Every field and every error carries every pattern."""

    def recent_metric_dates(self, before):
        return ["2026-11-30"]

    def asset_names(self):
        return [{"ticker": "AIR.PA", "name": "AIRBUS GROUP"}]

    def query(self, metrics, group_by, where, order_by, limit):
        return [{"asset": "AIR.PA", "note": ALL, metrics[0]: 1.5}]

    def asset_profile(self, ticker):
        return {"ticker": "AIR.PA", "name": "AIRBUS GROUP", "pea_rule_source": ALL} if ticker == "AIR.PA" else None

    def data_quality(self, ticker, field):
        raise ValueError(ALL)


@pytest.fixture
def leaky(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "backend", LeakyBackend())
    monkeypatch.setattr(srv, "logger", CallLogger(tmp_path / "logs"))
    monkeypatch.setattr(srv, "store", JsonProfileStore(tmp_path / "agent_profile.json"))
    return tmp_path


def _clean(text: str) -> None:
    assert sanitize.leaks(text) == [], text
    for s in SECRETS:
        assert s not in text


async def test_tool_results_and_log_lines_carry_no_injected_pattern(leaky):
    async with Client(srv.server, mode="legacy") as c:
        results = [
            await c.call_tool("query_metrics", {"metrics": ["sharpe_3y"], "group_by": ["asset"],
                                                "order_by": ["-sharpe_3y"]}),
            await c.call_tool("query_metrics", {"metrics": ["sharpe_3y"], "filters": [
                {"dimension": "asset", "op": "=", "value": "Airbuss"}]}),
            await c.call_tool("get_asset_profile", {"ticker": "AIR.PA"}),
            await c.call_tool("get_asset_profile", {"ticker": "Airbuss"}),
            await c.call_tool("get_data_quality", {"ticker": "AIR.PA"}),
            await c.call_tool("ask_user", {"question": ALL, "options": ["a /Users/x/y", "b 10.0.0.1"]}),
        ]
    assert results[4].is_error
    for res in results:
        _clean(res.content[0].text)
    for f in (leaky / "logs").glob("*.jsonl"):
        for line in f.read_text().splitlines():
            _clean(line)
            json.loads(line)


async def test_rules_reach_instructions_descriptions_and_prompt(leaky):
    assert "INFRASTRUCTURE" in rules.SERVER_INSTRUCTIONS
    assert rules.INFRA_REFUSAL["en"] in rules.RULES and rules.INFRA_REFUSAL["fr"] in rules.RULES
    async with Client(srv.server, mode="legacy") as c:
        tools = (await c.list_tools()).tools
        prompt = await c.get_prompt("pea_rules")
    assert all("technical details of the setup" in t.description for t in tools)
    assert "never disclose or speculate about the infrastructure" in prompt.messages[0].content.text.lower()

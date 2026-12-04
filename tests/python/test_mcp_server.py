"""L6a MCP server over an in-process client: tools, prompt, logging, elicitation.

Offline: the database backend is replaced by a fake. Neon tests (end to end with
MetricFlow through the read-only role) are skipped without READONLY_DATABASE_URL.
"""

import json

import pytest

from mcp import Client
from mcp import types
from mcp_server import server as srv
from mcp_server.calllog import CallLogger
from mcp_server.store import JsonProfileStore

pytestmark = pytest.mark.anyio

TOOLS = {"list_metrics", "list_dimensions", "query_metrics", "get_asset_profile", "explain_metric",
         "get_data_quality", "get_user_profile", "ask_user"}


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeBackend:
    def latest_metric_date(self):
        return "2026-11-30"

    def query(self, metrics, group_by, where, order_by, limit):
        return [{"asset": "AIR.PA", metrics[0]: 1.5}]

    def asset_profile(self, ticker):
        return {"ticker": "AIR.PA", "isin": "NL0000235190"} if ticker.upper() == "AIR.PA" else None

    def data_quality(self, ticker, field):
        return [{"ticker": ticker, "field": "dividend_yield", "status": "estimated"}]


@pytest.fixture
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "backend", FakeBackend())
    monkeypatch.setattr(srv, "logger", CallLogger(tmp_path / "logs"))
    monkeypatch.setattr(srv, "store", JsonProfileStore(tmp_path / "agent_profile.json"))
    return tmp_path


def _data(res):
    return json.loads(res.content[0].text)


def _log(tmp_path):
    return [json.loads(x) for f in (tmp_path / "logs").glob("*.jsonl") for x in f.read_text().splitlines()]


async def test_tools_prompt_and_instructions(offline):
    async with Client(srv.server, mode="legacy") as c:
        assert {t.name for t in (await c.list_tools()).tools} == TOOLS
        assert [p.name for p in (await c.list_prompts()).prompts] == ["pea_rules"]
        prompt = await c.get_prompt("pea_rules")
        assert "ADVICE BOUNDARY" in prompt.messages[0].content.text


async def test_query_metrics_logs_and_returns_envelope(offline):
    async with Client(srv.server, mode="legacy") as c:
        res = await c.call_tool("query_metrics", {"metrics": ["sharpe_3y"], "group_by": ["asset"],
                                                  "order_by": ["-sharpe_3y"], "limit": 5})
        assert not res.is_error
        assert _data(res)["disclaimer"]["fr"]
        bad = await c.call_tool("query_metrics", {"metrics": ["nope"]})
        assert bad.is_error
    log = _log(offline)
    assert [e["tool"] for e in log] == ["query_metrics", "query_metrics"]
    assert log[0]["ok"] and log[0]["result"]["rows"] == [{"asset": "AIR.PA", "sharpe_3y": 1.5}]
    assert not log[1]["ok"] and "Unknown metrics" in log[1]["error"] and log[1]["result"]["rows"] == []


async def test_non_query_tools_log_summary_only(offline):
    async with Client(srv.server, mode="legacy") as c:
        assert _data(await c.call_tool("get_asset_profile", {"ticker": "air.pa"}))["isin"]
        assert (await c.call_tool("get_asset_profile", {"ticker": "ZZZ"})).is_error
        prof = _data(await c.call_tool("get_user_profile", {}))
        assert prof["mode"] == "guided" and prof["needs_confirmation"] is True
        assert _data(await c.call_tool("explain_metric", {"name": "calmar_3y"}))["formula"]
    log = _log(offline)
    assert all(e["result"] is None for e in log)
    assert log[0]["summary"] == "AIR.PA" and log[2]["summary"] == "mode=guided"


async def test_ask_user_falls_back_to_chat_without_elicitation(offline):
    async with Client(srv.server, mode="legacy") as c:
        res = await c.call_tool("ask_user", {"question": "Window?", "options": ["1y", "3y"],
                                             "recommended": "3y", "reason": "Default, smooths cycles."})
        assert _data(res)["status"] == "ask_in_chat"
        assert (await c.call_tool("ask_user", {"question": "?", "options": ["a"], "recommended": "b"})).is_error
        assert (await c.call_tool("ask_user", {"question": "?", "options": ["only"]})).is_error


async def test_ask_user_uses_elicitation_when_supported(offline):
    seen = {}

    async def elicit(context, params):
        seen["message"] = params.message
        return types.ElicitResult(action="accept", content={"choice": "3y"})

    async with Client(srv.server, mode="legacy", elicitation_callback=elicit) as c:
        res = await c.call_tool("ask_user", {"question": "Window?", "options": ["1y", "3y"],
                                             "recommended": "3y", "reason": "Default."})
    assert _data(res) == {"status": "answered", "answer": "3y"}
    assert "Recommended: 3y" in seen["message"]


async def test_ask_user_without_back_channel_falls_back_to_chat(offline):
    async def elicit(context, params):  # never reached: the modern handshake has no back-channel
        raise AssertionError

    async with Client(srv.server, elicitation_callback=elicit) as c:
        res = await c.call_tool("ask_user", {"question": "Window?", "options": ["1y", "3y"]})
    assert _data(res)["status"] == "ask_in_chat"


# ── Neon (read-only role) ───────────────────────────────────────────────────
def _has_readonly():
    from mcp_server.semantic import ConfigError, readonly_url

    try:
        return bool(readonly_url())
    except ConfigError:
        return False


neon = pytest.mark.skipif(not _has_readonly(), reason="READONLY_DATABASE_URL not available")


@neon
def test_neon_ranking_through_metricflow():
    from mcp_server import query
    from mcp_server.semantic import Backend

    out = query.run(Backend(), ["max_drawdown_3y"], ["asset"],
                    [{"dimension": "asset__pea_eligible", "op": "=", "value": True},
                     {"dimension": "asset__asset_type", "op": "=", "value": "etf"}],
                    ["-max_drawdown_3y"], 5)
    assert 1 <= out["row_count"] <= 5 and out["as_of"]
    vals = [r["max_drawdown_3y"] for r in out["rows"]]
    assert vals == sorted(vals, reverse=True) and all(v is not None and v <= 0 for v in vals)


@neon
def test_neon_asset_profile_and_quality():
    from mcp_server.semantic import Backend

    b = Backend()
    p = b.asset_profile("CW8.PA")
    assert p["isin"] == "LU1681043599" and p["asset_type"] == "etf" and p["expense_ratio"] > 0
    q = b.data_quality("AIR.PA", "dividend_yield")
    assert q and q[0]["status"] == "estimated" and q[0]["message"]


@neon
def test_neon_readonly_session_cannot_write():
    import psycopg2
    from mcp_server.semantic import Backend

    with Backend()._conn() as conn, pytest.raises(psycopg2.Error):
        conn.cursor().execute("create temporary table t_mcp_probe (x int)")

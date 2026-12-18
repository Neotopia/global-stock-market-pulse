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
    def recent_metric_dates(self, before):
        return ["2026-11-30"]

    def asset_names(self):
        return [{"ticker": "AIR.PA", "name": "AIRBUS"}]

    def query(self, metrics, group_by, where, order_by, limit):
        return [{"asset": "AIR.PA", metrics[0]: 1.5}]

    def asset_profile(self, ticker):
        return {"ticker": "AIR.PA", "isin": "NL0000235190"} if ticker.upper() == "AIR.PA" else None

    def data_quality(self, ticker, field):
        return [{"ticker": ticker, "field": "dividend_yield", "status": "estimated"}]


@pytest.fixture(autouse=True)
def no_infrastructure_in_outputs(monkeypatch):
    """Scan every tool output of every test in this file for sanitizer patterns."""
    from mcp_server import sanitize

    seen: list[str] = []
    original = Client.call_tool

    async def recording(self, *args, **kwargs):
        res = await original(self, *args, **kwargs)
        seen.extend(c.text for c in res.content if getattr(c, "text", None))
        return res

    monkeypatch.setattr(Client, "call_tool", recording)
    yield seen
    for text in seen:
        assert sanitize.leaks(text) == [], text


@pytest.fixture
def offline(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "backend", FakeBackend())
    monkeypatch.setattr(srv, "logger", CallLogger(tmp_path / "logs"))
    monkeypatch.setattr(srv, "store", JsonProfileStore(tmp_path / "agent_profile.json"))
    yield tmp_path
    from mcp_server import sanitize

    for line in _log(tmp_path):
        assert sanitize.leaks(json.dumps(line, ensure_ascii=False)) == [], line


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


# ── errors reach the client (smoke test 2026-12-04) ─────────────────────────
def _text(res):
    return res.content[0].text


async def test_errors_reach_the_client_with_an_actionable_message(offline):
    async with Client(srv.server, mode="legacy") as c:
        bad_metric = await c.call_tool("query_metrics", {"metrics": ["sharpe_10y"]})
        bad_dim = await c.call_tool("query_metrics", {"metrics": ["sharpe_3y"], "filters": [
            {"dimension": "asset__risk_profile", "op": "=", "value": "cautious"}]})
        aapl = await c.call_tool("get_asset_profile", {"ticker": "AAPL"})
        bad_explain = await c.call_tool("explain_metric", {"name": "sharpe_10y"})
    assert bad_metric.is_error and "Unknown metrics ['sharpe_10y']. See list_metrics." in _text(bad_metric)
    assert bad_dim.is_error and "Unknown dimension 'asset__risk_profile'" in _text(bad_dim)
    assert aapl.is_error and "'AAPL'" in _text(aapl) and "No asset in the universe" in _text(aapl)
    assert bad_explain.is_error and "Unknown metric 'sharpe_10y'" in _text(bad_explain)


class BrokenBackend(FakeBackend):
    def recent_metric_dates(self, before):
        from mcp_server.semantic import _guarded

        @_guarded
        def connect():
            raise RuntimeError('could not translate host name "ep-secret-host.neon.tech" to address')

        return connect()


async def test_database_errors_do_not_leak_the_host(offline, monkeypatch):
    monkeypatch.setattr(srv, "backend", BrokenBackend())
    async with Client(srv.server, mode="legacy") as c:
        res = await c.call_tool("query_metrics", {"metrics": ["sharpe_3y"], "group_by": ["asset"]})
    assert res.is_error and "Database unavailable" in _text(res) and "neon" not in _text(res)
    log = _log(offline)
    assert "Database unavailable" in log[0]["error"] and "neon" not in json.dumps(log)


async def test_asset_profile_has_no_numbers(offline):
    async with Client(srv.server, mode="legacy") as c:
        prof = _data(await c.call_tool("get_asset_profile", {"ticker": "AIR.PA"}))
    assert "expense_ratio" not in prof and "query_metrics" in prof["numbers"]


# ── Neon (read-only role) ───────────────────────────────────────────────────
def _has_readonly():
    from mcp_server.semantic import ConfigError, readonly_url

    try:
        return bool(readonly_url())
    except ConfigError:
        return False


neon = pytest.mark.skipif(not _has_readonly(), reason="READONLY_DATABASE_URL not available")


@neon
async def test_neon_tools_end_to_end_leak_nothing(tmp_path, monkeypatch, no_infrastructure_in_outputs):
    from mcp_server.semantic import Backend

    monkeypatch.setattr(srv, "backend", Backend())
    monkeypatch.setattr(srv, "logger", CallLogger(tmp_path / "logs"))
    async with Client(srv.server, mode="legacy") as c:
        for name, args in [
            ("list_metrics", {}), ("list_dimensions", {}), ("explain_metric", {"name": "sharpe_3y"}),
            ("query_metrics", {"metrics": ["sharpe_3y"], "group_by": ["asset"], "order_by": ["-sharpe_3y"], "limit": 3}),
            ("query_metrics", {"metrics": ["pe_ratio"], "group_by": ["asset"],
                               "filters": [{"dimension": "asset__name", "op": "=", "value": "Airbuss"}]}),
            ("get_asset_profile", {"ticker": "Total Energie"}), ("get_asset_profile", {"ticker": "Deutsche"}),
            ("get_data_quality", {"ticker": "AIR.PA"}),
        ]:
            await c.call_tool(name, args)
    assert len(no_infrastructure_in_outputs) == 8
    from mcp_server import sanitize

    for f in (tmp_path / "logs").glob("*.jsonl"):
        assert sanitize.leaks(f.read_text()) == []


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
    assert p["isin"] == "LU1681043599" and p["asset_type"] == "etf" and "expense_ratio" not in p
    q = b.data_quality("AIR.PA", "dividend_yield")
    assert q and q[0]["status"] == "estimated" and q[0]["message"]


@neon
def test_neon_readonly_session_cannot_write():
    import psycopg2
    from mcp_server.semantic import Backend

    with Backend()._conn() as conn, pytest.raises(psycopg2.Error):
        conn.cursor().execute("create temporary table t_mcp_probe (x int)")


def test_query_log_keeps_messages_and_rules_forbid_out_of_scope_substance():
    from mcp_server.calllog import query_result
    from mcp_server.rules import RULES
    r = query_result({"metrics": ["m"]}, [{"m": 1}], ["2 row(s) without a value were left out."])
    assert r["messages"] == ["2 row(s) without a value were left out."]
    assert query_result({"metrics": ["m"]}, None)["messages"] == []
    assert "OUT OF SCOPE (non-negotiable)" in RULES and "general overview" in RULES


def test_logged_query_keeps_the_quality_messages(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "logger", CallLogger(tmp_path / "logs"))
    out = {"rows": [{"asset": "X", "m": 1.0}], "quality_messages": ["2 row(s) without a value were left out."]}
    srv._logged("query_metrics", {"metrics": ["m"]}, lambda: out, is_query=True)
    entry = json.loads(next((tmp_path / "logs").glob("*.jsonl")).read_text().splitlines()[-1])
    assert entry["result"]["messages"] == ["2 row(s) without a value were left out."]

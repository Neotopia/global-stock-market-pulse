"""PEA analysis MCP server (stdio). Run: python -m mcp_server

Eight tools, all read-only; numbers only through MetricFlow (query_metrics).
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import Field, create_model

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import NoBackChannelError
from mcp_server import catalog, query, resolve, rules
from mcp_server.calllog import CallLogger, query_result
from mcp_server.sanitize import sanitize, sanitize_text
from mcp_server.semantic import Backend, ConfigError, DatabaseUnavailable
from mcp_server.store import JsonProfileStore

server = MCPServer(name="pea-pulse", instructions=rules.SERVER_INSTRUCTIONS, version="0.1.0")
backend = Backend()
store = JsonProfileStore()
logger = CallLogger()


class NotFound(LookupError):
    """An unknown ticker or metric: the message tells the agent what to do next."""


def client_message(exc: Exception) -> str:
    """The text the agent sees and the log keeps. Anticipated errors keep their own
    message; database errors and crashes get a fixed text that names no host."""
    if isinstance(exc, (query.ValidationError, NotFound, ValueError)):
        return sanitize_text(str(exc))
    if isinstance(exc, (DatabaseUnavailable, ConfigError)):
        return DatabaseUnavailable.MESSAGE
    return f"Internal error ({type(exc).__name__}); no details are shown."


def _logged(tool: str, arguments: dict, fn, summarize=lambda r: None, is_query=False):
    start = time.monotonic()
    try:
        out = fn()
    except Exception as exc:  # logged, then returned to the agent as a readable tool error
        message = client_message(exc)
        logger.write(
            tool=tool, arguments=arguments, ok=False, error=f"{type(exc).__name__}: {message}",
            duration_ms=(time.monotonic() - start) * 1000,
            result=query_result(arguments, None) if is_query else None,
        )
        raise ToolError(message) from None
    out = sanitize(out)  # every tool result: no infrastructure detail reaches the agent
    logger.write(
        tool=tool, arguments=arguments, ok=True, error=None,
        duration_ms=(time.monotonic() - start) * 1000,
        result=query_result({**arguments, "filters": out.get("resolved_filters") or arguments.get("filters")},
                            out.get("rows"), out.get("quality_messages")) if is_query else None,
        summary=None if is_query else summarize(out),
    )
    return out


@server.tool(description=rules.tool_description("list_metrics"))
def list_metrics() -> dict:
    return _logged("list_metrics", {}, lambda: {"metrics": catalog.list_metrics(), "defaults": rules.DEFAULTS},
                   lambda r: f"{len(r['metrics'])} metric families")


@server.tool(description=rules.tool_description("list_dimensions"))
def list_dimensions() -> dict:
    return _logged("list_dimensions", {}, lambda: {"dimensions": catalog.list_dimensions()},
                   lambda r: f"{len(r['dimensions'])} dimensions")


@server.tool(description=rules.tool_description("query_metrics"))
def query_metrics(
    metrics: list[str],
    group_by: list[str] | None = None,
    filters: list[dict[str, Any]] | None = None,
    order_by: list[str] | None = None,
    limit: int | None = None,
) -> dict:
    args = {"metrics": metrics, "group_by": group_by, "filters": filters, "order_by": order_by, "limit": limit}
    return _logged("query_metrics", args,
                   lambda: query.run(backend, metrics, group_by, filters, order_by, limit), is_query=True)


NUMBERS_NOTE = ("Descriptive fields only. For numbers (expense_ratio, returns, risk, P/E...) call "
                "query_metrics with a filter {dimension: asset, op: '=', value: <ticker>}.")


@server.tool(description=rules.tool_description("get_asset_profile"))
def get_asset_profile(ticker: str) -> dict:
    def fn():
        profile = backend.asset_profile(ticker)
        note = None
        if profile is None:
            res = resolve.resolve(ticker, backend.asset_names())
            if res["status"] == "ambiguous":
                return {"status": "ambiguous_name", "candidates": res["candidates"], "message": resolve.message(res)}
            if res["status"] == "none":
                raise NotFound(resolve.message(res))
            profile, note = backend.asset_profile(res["ticker"]), resolve.message(res)
            if profile is None:
                raise NotFound(resolve.message({**res, "status": "none", "close": []}))
        out = {**profile, "numbers": NUMBERS_NOTE}
        if note:
            out["resolved_name"] = note
        return out

    return _logged("get_asset_profile", {"ticker": ticker}, fn, lambda r: r.get("ticker") or r.get("status"))


@server.tool(description=rules.tool_description("explain_metric"))
def explain_metric(name: str) -> dict:
    def fn():
        info = catalog.explain_metric(name)
        if info is None:
            raise NotFound(f"Unknown metric {name!r}. See list_metrics for the names.")
        return info

    return _logged("explain_metric", {"name": name}, fn, lambda r: r["name"])


@server.tool(description=rules.tool_description("get_data_quality"))
def get_data_quality(ticker: str, field: str | None = None) -> dict:
    return _logged("get_data_quality", {"ticker": ticker, "field": field},
                   lambda: {"ticker": ticker, "field": field, "statuses": backend.data_quality(ticker, field),
                            "note": "A field with no row here is 'reported' as is."},
                   lambda r: f"{len(r['statuses'])} rows")


@server.tool(description=rules.tool_description("get_user_profile"))
def get_user_profile() -> dict:
    def fn():
        p = store.get()
        return {
            **p,
            "needs_confirmation": rules.needs_confirmation(p["mode"]),
            "recommended_risk_measure_when_no_intent": rules.recommended_risk_measure(None, p["risk_profile"]),
            "note": "The risk profile only pre-selects criteria and recommended options; never use it to select or rank assets.",
        }

    return _logged("get_user_profile", {}, fn, lambda r: f"mode={r['mode']}")


def ask_in_chat(question: str, options: list[str], recommended: str | None, reason: str | None) -> dict:
    return {
        "status": "ask_in_chat",
        "instruction": "This client does not support elicitation: ask this question in chat and wait for the answer.",
        "question": question,
        "options": options,
        "recommended": recommended,
        "reason": reason,
    }


def answer_model(options: list[str]):
    return create_model("Answer", choice=(Literal[tuple(options)], Field(description="Your choice")))


@server.tool(description=rules.tool_description("ask_user"))
async def ask_user(question: str, options: list[str], recommended: str | None = None,
                   reason: str | None = None, ctx: Context | None = None) -> dict:
    args = {"question": question, "options": options, "recommended": recommended, "reason": reason}
    start = time.monotonic()
    error = None
    try:
        if not 2 <= len(options) <= 6:
            raise ValueError("Give 2 to 6 options.")
        if recommended is not None and recommended not in options:
            raise ValueError("recommended must be one of the options.")
        caps = ctx.session.client_capabilities if ctx is not None else None
        if caps is None or getattr(caps, "elicitation", None) is None:
            out = ask_in_chat(question, options, recommended, reason)
        else:
            label = question + (f"\nRecommended: {recommended} — {reason}" if recommended else "")
            try:
                res = await ctx.elicit(label, answer_model(options))
            except NoBackChannelError:  # newer protocol without server-initiated requests
                res = None
            if res is None:
                out = ask_in_chat(question, options, recommended, reason)
            elif res.action == "accept":
                out = {"status": "answered", "answer": res.data.choice}
            else:
                out = {"status": res.action, "instruction": "The user did not answer: ask in chat or stop."}
        return sanitize(out)
    except Exception as exc:
        error = f"{type(exc).__name__}: {client_message(exc)}"
        raise ToolError(client_message(exc)) from None
    finally:
        logger.write(tool="ask_user", arguments=args, ok=error is None, error=error,
                     duration_ms=(time.monotonic() - start) * 1000,
                     summary=None if error else locals().get("out", {}).get("status"))


@server.prompt(name="pea_rules", description="The PEA assistant's rules: modes, advice boundary, risk measure, language.")
def pea_rules() -> str:
    return rules.RULES


def main() -> None:
    server.run("stdio")

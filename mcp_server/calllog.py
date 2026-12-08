"""Tool-call log, one JSON line per call in logs/agent/YYYY-MM-DD.jsonl.

Shared contract with the eval harness (L6b):
{"ts", "conversation_id", "tool", "arguments", "ok", "error", "duration_ms",
 "result", "summary"}. Every line goes through mcp_server.sanitize first. `result` is set for query_metrics only:
{"metrics", "group_by", "filters", "order_by", "limit", "rows" (<= 50)}; other tools
log result null and a short `summary` string.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from mcp_server.sanitize import sanitize

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / "logs" / "agent"
MAX_ROWS = 50


def query_result(arguments: dict, rows: list[dict] | None, messages: list[str] | None = None) -> dict:
    """The query as executed, its rows, and the messages the agent saw (counts quoted from
    them, such as rows left out, are tool output too)."""
    return {
        "metrics": list(arguments.get("metrics") or []),
        "group_by": list(arguments.get("group_by") or []),
        "filters": list(arguments.get("filters") or []),
        "order_by": list(arguments.get("order_by") or []),
        "limit": arguments.get("limit"),
        "rows": list(rows or [])[:MAX_ROWS],
        "messages": [str(m) for m in (messages or [])],
    }


class CallLogger:
    def __init__(self, directory: Path = DEFAULT_DIR) -> None:
        self.directory = Path(directory)

    def write(self, *, tool, arguments, ok, error, duration_ms, result=None, summary=None,
              conversation_id=None, now: dt.datetime | None = None) -> dict:
        now = now or dt.datetime.now(dt.UTC)
        entry = {
            "ts": now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "conversation_id": conversation_id,
            "tool": tool,
            "arguments": arguments,
            "ok": ok,
            "error": error,
            "duration_ms": int(duration_ms),
            "result": result,
            "summary": summary,
        }
        entry = sanitize(entry)  # no infrastructure detail in any log line
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / f"{now:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        return entry

"""Read the agent tool-call log written by mcp_server (L6a). Read-only.

Contract: one JSON object per line in logs/agent/YYYY-MM-DD.jsonl with keys ts,
conversation_id, tool, arguments, ok, error, duration_ms and result
({metrics, group_by, filters, order_by, limit, rows}).

A run of one question is matched to its calls by conversation_id when the log has
one, otherwise by the time window [started, ended] the runner recorded.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[1] / "logs" / "agent"


def parse_ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def read_log(path: Path) -> list[dict]:
    calls = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            calls.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: invalid JSON line") from exc
    return calls


def read_logs(log_dir: Path = LOG_DIR, days: list[str] | None = None) -> list[dict]:
    files = sorted(log_dir.glob("*.jsonl"))
    if days:
        files = [f for f in files if f.stem in days]
    calls = [c for f in files for c in read_log(f)]
    return sorted(calls, key=lambda c: parse_ts(c["ts"]))


def calls_for_run(
    calls: list[dict],
    conversation_id: str | None = None,
    started: str | None = None,
    ended: str | None = None,
) -> list[dict]:
    if conversation_id:
        return [c for c in calls if c.get("conversation_id") == conversation_id]
    if not (started and ended):
        raise ValueError("need a conversation_id or a started/ended window")
    lo, hi = parse_ts(started), parse_ts(ended)
    return [c for c in calls if lo <= parse_ts(c["ts"]) <= hi]

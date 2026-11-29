"""Check free-tier platform usage after each data refresh.

Writes a Markdown table to the GitHub Actions job summary
($GITHUB_STEP_SUMMARY, or stdout when run locally) and emits
::warning:: / ::error:: annotations when a threshold is crossed.

Checks:
- Neon storage: pg_database_size(current_database()) against the free-tier
  limit. Warning at 70 %, exit code 1 at 90 % (the workflow step fails).
- Workflow duration: minutes since JOB_STARTED_AT (epoch seconds, set by an
  earlier workflow step) or --duration-minutes. Warning above 20 minutes.
- Neon compute hours: optional, only when NEON_API_KEY and NEON_PROJECT_ID
  are set; otherwise skipped with a notice.

Public CI logs: this script prints only sizes, percentages and durations,
never the connection string, hostname, database name or any row.

Usage:
    python scripts/ops/check_limits.py [--duration-minutes N]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass

# --- Thresholds (single source of truth) ------------------------------------
NEON_STORAGE_LIMIT_BYTES = 512 * 1024 * 1024  # 0.5 GB free tier
STORAGE_WARN_PCT = 70.0
STORAGE_FAIL_PCT = 90.0
RUN_DURATION_WARN_MINUTES = 20.0
NEON_COMPUTE_LIMIT_HOURS = 100.0  # free tier compute-hours per month
COMPUTE_WARN_PCT = 70.0
NEON_API_BASE = "https://console.neon.tech/api/v2"
# -----------------------------------------------------------------------------

OK, WARN, FAIL, SKIP = "ok", "warning", "fail", "skipped"


@dataclass
class Check:
    name: str
    value: str
    status: str
    detail: str = ""


def storage_status(size_bytes: int, limit_bytes: int = NEON_STORAGE_LIMIT_BYTES) -> tuple[float, str]:
    """Return (percent used, status) for a database size."""
    pct = 100.0 * size_bytes / limit_bytes
    if pct >= STORAGE_FAIL_PCT:
        return pct, FAIL
    if pct >= STORAGE_WARN_PCT:
        return pct, WARN
    return pct, OK


def duration_status(minutes: float) -> str:
    return WARN if minutes > RUN_DURATION_WARN_MINUTES else OK


def compute_status(hours: float, limit_hours: float = NEON_COMPUTE_LIMIT_HOURS) -> tuple[float, str]:
    pct = 100.0 * hours / limit_hours
    return pct, (WARN if pct >= COMPUTE_WARN_PCT else OK)


def duration_minutes(arg_minutes: float | None, env: dict, now: float) -> float | None:
    """Duration from the argument, else from JOB_STARTED_AT in env, else None."""
    if arg_minutes is not None:
        return arg_minutes
    started = env.get("JOB_STARTED_AT")
    if not started:
        return None
    try:
        return (now - float(started)) / 60.0
    except ValueError:
        return None


def exit_code(checks: list[Check]) -> int:
    return 1 if any(c.status == FAIL for c in checks) else 0


def render_summary(checks: list[Check]) -> str:
    icon = {OK: "✅", WARN: "⚠️", FAIL: "❌", SKIP: "➖"}
    lines = ["## Platform limits", "", "| Check | Usage | Status | Note |", "|---|---|---|---|"]
    for c in checks:
        lines.append(f"| {c.name} | {c.value} | {icon[c.status]} {c.status} | {c.detail} |")
    return "\n".join(lines) + "\n"


def annotate(c: Check) -> None:
    if c.status == WARN:
        print(f"::warning title={c.name}::{c.value} {c.detail}".rstrip())
    elif c.status == FAIL:
        print(f"::error title={c.name}::{c.value} {c.detail}".rstrip())
    elif c.status == SKIP:
        print(f"::notice title={c.name}::{c.detail}")


def check_storage(database_url: str) -> Check:
    import psycopg2  # imported here so unit tests need no driver

    try:
        conn = psycopg2.connect(database_url, connect_timeout=15)
    except Exception as exc:  # never echo the message: it can contain the host
        return Check("Neon storage", "n/a", FAIL, f"connection failed ({type(exc).__name__})")
    try:
        with conn.cursor() as cur:
            # the free-tier quota covers every database of the Neon project
            cur.execute("SELECT sum(pg_database_size(datname)) FROM pg_database WHERE NOT datistemplate")
            size = int(cur.fetchone()[0])
    finally:
        conn.close()
    pct, status = storage_status(size)
    detail = {
        WARN: f"above {STORAGE_WARN_PCT:.0f} %",
        FAIL: f"above {STORAGE_FAIL_PCT:.0f} %, free up space",
    }.get(status, "")
    value = f"{size / 1024**2:.1f} MB / {NEON_STORAGE_LIMIT_BYTES / 1024**2:.0f} MB ({pct:.1f} %)"
    return Check("Neon storage", value, status, detail)


def check_compute(api_key: str | None, project_id: str | None) -> Check:
    if not api_key or not project_id:
        return Check("Neon compute hours", "n/a", SKIP,
                     "NEON_API_KEY / NEON_PROJECT_ID not set, check skipped")
    req = urllib.request.Request(
        f"{NEON_API_BASE}/projects/{project_id}",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            project = json.load(resp)["project"]
        seconds = float(project.get("compute_time_seconds", 0))
    except Exception as exc:
        return Check("Neon compute hours", "n/a", SKIP, f"API call failed ({type(exc).__name__})")
    hours = seconds / 3600.0
    pct, status = compute_status(hours)
    return Check("Neon compute hours", f"{hours:.1f} h / {NEON_COMPUTE_LIMIT_HOURS:.0f} h ({pct:.1f} %)",
                 status, f"above {COMPUTE_WARN_PCT:.0f} %" if status == WARN else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--duration-minutes", type=float, default=None)
    args = parser.parse_args(argv)

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    checks: list[Check] = []
    db_url = os.environ.get("DATABASE_URL")
    checks.append(check_storage(db_url) if db_url
                  else Check("Neon storage", "n/a", FAIL, "DATABASE_URL not set"))

    minutes = duration_minutes(args.duration_minutes, dict(os.environ), time.time())
    if minutes is None:
        checks.append(Check("Run duration", "n/a", SKIP, "JOB_STARTED_AT not set, check skipped"))
    else:
        st = duration_status(minutes)
        checks.append(Check("Run duration", f"{minutes:.1f} min", st,
                            f"above {RUN_DURATION_WARN_MINUTES:.0f} min" if st == WARN else ""))

    checks.append(check_compute(os.environ.get("NEON_API_KEY"), os.environ.get("NEON_PROJECT_ID")))

    for c in checks:
        annotate(c)
    summary = render_summary(checks)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(summary)
    else:
        print(summary)
    return exit_code(checks)


if __name__ == "__main__":
    sys.exit(main())

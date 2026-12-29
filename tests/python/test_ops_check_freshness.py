"""Freshness rules, and the workflow that alerts and relaunches."""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "ops"))
import check_freshness as cf  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
CHECK = yaml.safe_load((WORKFLOWS / "data-check.yml").read_text())
REFRESH = yaml.safe_load((WORKFLOWS / "refresh-data.yml").read_text())
STEPS = {s.get("name"): s for s in CHECK["jobs"]["check"]["steps"]}


def late(prices, estr, snapshot, today):
    dates = {name: prices for name in cf.MAX_MISSING_DAYS} | {"€STR (ECB)": estr}
    return {s.name for s in cf.assess(dates, {snapshot: 600}, today) if s.late}


SNAP = date(2026, 11, 10)


@pytest.mark.parametrize("prices, estr, today", [
    # Monday run started on Tuesday morning, checked right after, then on Wednesday noon
    (date(2026, 11, 9), date(2026, 11, 6), date(2026, 11, 10)),
    (date(2026, 11, 9), date(2026, 11, 6), date(2026, 11, 11)),
    # Wednesday run started on Thursday morning, checked on Friday noon
    (date(2026, 11, 11), date(2026, 11, 10), date(2026, 11, 13)),
    # Easter: Friday 26 and Monday 29 March 2027 are holidays
    (date(2027, 3, 25), date(2027, 3, 24), date(2027, 3, 31)),
])
def test_normal_weeks_raise_no_alert(prices, estr, today):
    assert late(prices, estr, today, today) == set()


@pytest.mark.parametrize("prices, estr, today", [
    (date(2026, 11, 4), date(2026, 11, 3), date(2026, 11, 11)),     # Monday run missed
    (date(2026, 11, 9), date(2026, 11, 6), date(2026, 11, 13)),     # Wednesday run missed
])
def test_a_missed_run_is_seen_at_the_next_check(prices, estr, today):
    assert late(prices, estr, today, today) == set(cf.MAX_MISSING_DAYS)


def test_fundamentals_and_missing_data():
    today = date(2026, 11, 20)
    fresh = date(2026, 11, 19)
    assert late(fresh, fresh, date(2026, 11, 11), today) == set()
    assert late(fresh, fresh, date(2026, 11, 10), today) == {"Fundamentals"}
    assert all(s.late for s in cf.assess({}, {}, today))


def test_report_names_the_late_source_only_with_dates():
    text = cf.report([cf.Source("€STR (ECB)", date(2026, 12, 1), True)], date(2026, 12, 11))
    assert "| €STR (ECB) | 2026-12-01 | **late** |" in text


def test_check_runs_after_each_refresh_even_a_failed_one():
    job = REFRESH["jobs"]["check"]
    assert job["uses"] == "./.github/workflows/data-check.yml"
    assert job["needs"] == "refresh" and job["if"] == "always()"
    assert job["with"] == {"after_refresh": True}
    assert job["permissions"] == CHECK["permissions"]
    assert set(job["secrets"]) == {"DATABASE_URL"}


def test_relaunch_only_from_the_scheduled_check():
    condition = STEPS["Relaunch a refresh"]["if"]
    assert "late == 'true'" in condition and "!inputs.after_refresh" in condition
    assert "gh workflow run refresh-data.yml" in STEPS["Relaunch a refresh"]["run"]
    triggers = CHECK.get("on", CHECK.get(True))   # PyYAML reads the bare key `on` as True
    assert triggers["schedule"] == [{"cron": "0 12 * * 3,5"}]

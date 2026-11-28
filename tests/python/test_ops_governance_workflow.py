"""Validate .github/workflows/governance-review.yml."""

from pathlib import Path

import yaml

PATH = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "governance-review.yml"
WF = yaml.safe_load(PATH.read_text())
TRIGGERS = WF.get("on", WF.get(True))  # PyYAML reads the bare key `on` as True


def test_triggers():
    assert TRIGGERS["schedule"] == [{"cron": "0 8 1 1,4,7,10 *"}]
    assert "workflow_dispatch" in TRIGGERS


def test_least_privilege():
    assert WF["permissions"] == {"issues": "write"}
    for job in WF["jobs"].values():
        assert "permissions" not in job


def test_issue_checklist():
    run = WF["jobs"]["open-issue"]["steps"][0]["run"]
    assert '"Quarterly data governance review"' in run
    assert run.count("- [ ] ") == 5
    assert "docs/data_governance.md" in run and "pre-commit run --all-files" in run


def test_only_default_token():
    text = PATH.read_text()
    assert "secrets." in text
    assert set(s.split("}")[0].strip() for s in text.split("secrets.")[1:]) == {"GITHUB_TOKEN"}

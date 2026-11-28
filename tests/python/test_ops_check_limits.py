"""Unit tests for the pure threshold logic of scripts/ops/check_limits.py."""

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "check_limits.py"
_spec = importlib.util.spec_from_file_location("check_limits", _PATH)
cl = importlib.util.module_from_spec(_spec)
import sys as _sys
_sys.modules["check_limits"] = cl
_spec.loader.exec_module(cl)

LIMIT = cl.NEON_STORAGE_LIMIT_BYTES


@pytest.mark.parametrize("fraction,expected", [
    (0.0, cl.OK), (0.69, cl.OK), (0.70, cl.WARN), (0.89, cl.WARN), (0.90, cl.FAIL), (1.2, cl.FAIL),
])
def test_storage_status(fraction, expected):
    pct, status = cl.storage_status(-(-LIMIT * int(fraction * 100) // 100))
    assert status == expected
    assert pct == pytest.approx(fraction * 100, abs=0.01)


def test_duration_status():
    assert cl.duration_status(20.0) == cl.OK
    assert cl.duration_status(20.1) == cl.WARN


def test_compute_status():
    assert cl.compute_status(10)[1] == cl.OK
    assert cl.compute_status(cl.NEON_COMPUTE_LIMIT_HOURS * 0.7)[1] == cl.WARN


def test_duration_minutes_sources():
    assert cl.duration_minutes(5.0, {"JOB_STARTED_AT": "0"}, 6000) == 5.0
    assert cl.duration_minutes(None, {"JOB_STARTED_AT": "0"}, 600) == 10.0
    assert cl.duration_minutes(None, {}, 600) is None
    assert cl.duration_minutes(None, {"JOB_STARTED_AT": "x"}, 600) is None


def test_exit_code_only_on_fail():
    ok = cl.Check("a", "1", cl.OK)
    assert cl.exit_code([ok, cl.Check("b", "2", cl.WARN), cl.Check("c", "", cl.SKIP)]) == 0
    assert cl.exit_code([ok, cl.Check("d", "3", cl.FAIL)]) == 1


def test_compute_skipped_without_key():
    assert cl.check_compute(None, "p").status == cl.SKIP
    assert cl.check_compute("k", None).status == cl.SKIP


def test_storage_connection_error_hides_details(monkeypatch):
    import sys, types
    fake = types.SimpleNamespace(connect=lambda *a, **k: (_ for _ in ()).throw(
        RuntimeError("could not connect to host secret-host.neon.tech")))
    monkeypatch.setitem(sys.modules, "psycopg2", fake)
    c = cl.check_storage("postgresql://u:p@secret-host.neon.tech/db")
    assert c.status == cl.FAIL
    assert "secret-host" not in c.detail + c.value


def test_main_writes_summary_without_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cl, "check_storage",
                        lambda url: cl.Check("Neon storage", "100.0 MB / 512 MB (19.5 %)", cl.OK))
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:pw@host.example/db")  # pragma: allowlist secret
    monkeypatch.delenv("NEON_API_KEY", raising=False)
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert cl.main(["--duration-minutes", "25"]) == 0
    text = summary.read_text() + capsys.readouterr().out
    assert "## Platform limits" in text and "::warning title=Run duration" in text
    assert "host.example" not in text and "pw" not in text

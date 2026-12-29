"""Source outages: retries, tolerated age of the stored data, and the two ECB loaders."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
import requests

from ingest import ecb_estr, ecb_fx
from ingest.resilience import SourceUnavailable, accept_stored_data, get_with_retry

DOWN = SourceUnavailable("down")


def fake_get(*answers):
    """Each answer is a status code or an exception; the last one is repeated."""
    calls = []

    def get(url, timeout, headers):
        answer = answers[min(len(calls), len(answers) - 1)]
        calls.append(url)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(status_code=answer)
    return get, calls


@pytest.mark.parametrize("problem", [503, 429, requests.ReadTimeout(), requests.ConnectionError()])
def test_temporary_error_is_retried(problem):
    get, calls = fake_get(problem, 200)
    waits = []
    assert get_with_retry("u", source="S", get=get, sleep=waits.append).status_code == 200
    assert len(calls) == 2 and waits == [10.0]


def test_gives_up_after_three_attempts():
    get, calls = fake_get(503)
    waits = []
    with pytest.raises(SourceUnavailable, match="HTTP 503"):
        get_with_retry("u", source="S", get=get, sleep=waits.append)
    assert len(calls) == 3 and waits == [10.0, 30.0]


@pytest.mark.parametrize("status", [400, 404])
def test_permanent_answer_is_not_retried(status):
    get, calls = fake_get(status)
    assert get_with_retry("u", source="S", get=get, sleep=pytest.fail).status_code == status
    assert len(calls) == 1


def test_stored_data_accepted_up_to_the_limit(capsys):
    accept_stored_data("S", date(2026, 12, 22), date(2026, 12, 29), 7, DOWN)
    assert "::warning::S did not answer" in capsys.readouterr().out
    for last in (date(2026, 12, 21), None):
        with pytest.raises(SourceUnavailable):
            accept_stored_data("S", last, date(2026, 12, 29), 7, DOWN)


def down(*args):
    raise DOWN


def duckdb_pipeline(module, tmp_path):
    dlt = pytest.importorskip("dlt")
    pytest.importorskip("duckdb")
    return module.make_pipeline(dlt.destinations.duckdb(str(tmp_path / "t.duckdb")),
                                pipelines_dir=str(tmp_path / "pipelines"))


def test_estr_outage(tmp_path):
    pipe = duckdb_pipeline(ecb_estr, tmp_path)
    with pytest.raises(SourceUnavailable):
        ecb_estr.run_estr(pipe, down)                                    # nothing stored yet
    csv = f"KEY,TIME_PERIOD,OBS_VALUE\n{ecb_estr.SERIES_KEY},2026-12-24,1.9\n"
    ecb_estr.run_estr(pipe, lambda start: csv)
    assert ecb_estr.run_estr(pipe, down, today=date(2026, 12, 29)) == 0
    with pytest.raises(SourceUnavailable):
        ecb_estr.run_estr(pipe, down, today=date(2027, 1, 5))
    with pytest.raises(SourceUnavailable):
        ecb_estr.run_estr(pipe, down, full=True, today=date(2026, 12, 29))


def test_fx_outage_keeps_the_currencies_already_read(tmp_path):
    pipe = duckdb_pipeline(ecb_fx, tmp_path)

    def csv(cur, day):
        return f"KEY,TIME_PERIOD,OBS_VALUE\n{ecb_fx.series_key(cur)},{day},1.1\n"

    three = ["USD", "GBP", "CHF"]
    ecb_fx.run_fx(pipe, lambda cur, start: csv(cur, "2026-12-24"), currencies=three)
    asked = []

    def down_after_usd(cur, start):
        asked.append(cur)
        return csv(cur, "2026-12-28") if cur == "USD" else down()

    assert ecb_fx.run_fx(pipe, down_after_usd, currencies=three, today=date(2026, 12, 29)) == 1
    assert asked == ["USD", "GBP"]                                       # CHF not asked: ECB is down
    assert ecb_fx.read_last_dates(pipe) == {
        "USD": date(2026, 12, 28), "GBP": date(2026, 12, 24), "CHF": date(2026, 12, 24)}
    with pytest.raises(SourceUnavailable):
        ecb_fx.run_fx(pipe, down_after_usd, currencies=three, today=date(2027, 1, 5))

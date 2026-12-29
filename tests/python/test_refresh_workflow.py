"""The refresh workflow builds every PEA model after the price loads, never before.

Built before the loads, mart_pea_overview and sem_asset_month stayed one load behind
prices_daily_eur and the run failed (2026-12-08 to 2026-12-17).
"""

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "refresh-data.yml"


def _job():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["refresh"]


def _index(runs, text):
    hits = [i for i, r in enumerate(runs) if text in r]
    assert len(hits) == 1, (text, hits)
    return hits[0]


def test_pea_models_are_built_once_after_the_loads():
    job = _job()
    runs = [s.get("run", "") for s in job["steps"]]
    after = job["env"]["PEA_AFTER_LOADS"].split()
    final = "dbt build --select " + " ".join("+" + m for m in after)
    last = _index(runs, final)
    for load in ("load_data.py --dlt-prices", "ingest.ecb_estr", "ingest.ecb_fx", "--fundamentals-if-due"):
        assert _index(runs, load) < last
    assert "prices_daily_eur+" in after  # the trailing + takes every model that reads the prices


def test_steps_before_the_loads_leave_the_pea_models_out():
    runs = [s.get("run", "") for s in _job()["steps"]]
    assert "$PEA_AFTER_LOADS" in runs[_index(runs, "dbt run --exclude")]


def test_prices_view_is_recreated_right_after_the_first_build():
    """2026-12-20: the staging rebuild dropped the view (cascade) and later steps failed on it."""
    runs = [s.get("run", "") for s in _job()["steps"]]
    first = runs[_index(runs, "dbt run --exclude")].splitlines()
    assert first[-1].strip() == "dbt run --select prices_daily_eur"
    assert runs[_index(runs, "dbt test")].strip() == "dbt test --exclude $PEA_AFTER_LOADS"


def test_two_runs_never_overlap_and_the_running_one_is_kept():
    concurrency = yaml.safe_load(WORKFLOW.read_text())["concurrency"]
    assert concurrency == {"group": "refresh-data", "cancel-in-progress": False}

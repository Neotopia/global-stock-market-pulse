"""L5 semantic layer checks.

Offline (everywhere): the metric YAML carries the documented defaults and the
survivorship message on every metric over 3 years or more.

Neon (skipped without DATABASE_URL or without `mf`): every default metric, read
through `mf query`, matches a hand-written SQL computed straight from
prices_daily_eur / stg_fundamentals / dim_asset for a few tickers at their latest
month-end date. The SQL is written independently of models/semantic (single
ticker, correlated subqueries) so a bug in the model does not repeat here.
"""

import csv
import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SEMANTIC_YML = ROOT / "models" / "semantic" / "_semantic.yml"

DEFAULT_METRICS = [
    "return_ann_3y",
    "volatility_ann_3y",
    "max_drawdown_3y",
    "sharpe_3y",
    "sortino_3y",
    "calmar_3y",
    "avg_traded_value_eur_1m",
]
FUNDAMENTAL_METRICS = ["pe_ratio", "dividend_yield", "net_margin", "debt_to_equity"]
STOCKS = ["AIR.PA", "SAP.DE", "AZN.L"]  # EUR, EUR, pence -> GBP -> EUR
ETF = "CW8.PA"


def _metrics():
    return {m["name"]: m for m in yaml.safe_load(SEMANTIC_YML.read_text())["metrics"]}


def test_every_long_window_metric_carries_survivorship_message():
    for name, m in _metrics().items():
        years = m["config"]["meta"].get("window_years")
        if years and years >= 3:
            assert m["config"]["meta"].get("quality_message") == "price_history_survivorship", name


def test_default_variants_are_declared():
    metrics = _metrics()
    for name in DEFAULT_METRICS + FUNDAMENTAL_METRICS + ["expense_ratio", "return_ann_1y", "return_ann_5y"]:
        assert metrics[name]["config"]["meta"]["is_default_variant"] is True, name
    for name in ("sharpe_3y", "sortino_3y"):
        assert metrics[name]["config"]["meta"]["risk_free"] == "estr"
        assert metrics[name]["config"]["meta"]["frequency"] == "monthly"


# ── Neon ─────────────────────────────────────────────────────────────────────


def _has_database_url() -> bool:
    try:
        from dotenv import find_dotenv, load_dotenv

        load_dotenv(find_dotenv(usecwd=True))
        load_dotenv(ROOT.parents[2] / ".env")  # worktree: main checkout's .env
    except ImportError:
        pass
    return bool(os.environ.get("DATABASE_URL"))


def _mf_path():
    venv_mf = Path(os.sys.executable).parent / "mf"
    return str(venv_mf) if venv_mf.exists() else shutil.which("mf")


neon = pytest.mark.skipif(
    not _has_database_url() or not _mf_path(), reason="DATABASE_URL or mf not available"
)

# Hand-written reference for one ticker at its latest month-end, 3-year window,
# monthly returns, €STR risk-free. :t is the ticker.
MANUAL_SQL = """
with d as (
    select price_date, adj_close_eur::float8 as c, rf_daily_rate::float8 as rf,
           coalesce(price_date - lag(price_date) over (order by price_date), 0) as gap
    from public.prices_daily_eur
    where ticker = %(t)s and adj_close_eur > 0
),
me as (  -- month-end closes and the €STR accrued since the previous price row
    select date_trunc('month', price_date)::date as mon, max(price_date) as dt,
           sum(rf * gap) as rf_m
    from d group by 1
),
m as (
    select me.mon, me.dt, me.rf_m, d.c from me join d on d.price_date = me.dt
),
last as (select max(mon) as mon, max(dt) as dt from m),
w as (  -- 37 month-ends: the start close and the 36 returns that follow
    select m.*, m.c / lag(m.c) over (order by m.mon) - 1 as r
    from m, last where m.mon >= (last.mon - interval '36 months')::date
),
rets as (select r, r - rf_m as ex from w where r is not null)
select
    (select dt from last) as dt,
    power((select c from w order by mon desc limit 1) / (select c from w order by mon limit 1),
          365.25 / ((select dt from w order by mon desc limit 1) - (select dt from w order by mon limit 1))) - 1
        as return_ann_3y,
    (select stddev_samp(r) * sqrt(12) from rets) as volatility_ann_3y,
    (select min(w1.c / (select max(w2.c) from w w2 where w2.mon <= w1.mon) - 1) from w w1) as max_drawdown_3y,
    (select avg(ex) * 12 / (stddev_samp(r) * sqrt(12)) from rets) as sharpe_3y,
    (select avg(ex) * 12 / (sqrt(avg(power(least(ex, 0), 2))) * sqrt(12)) from rets) as sortino_3y,
    (select count(*) from rets) as n_returns,
    (select avg(p.adj_close_eur::float8 * s.volume)
       from public.prices_daily_eur p
       join public_staging.stg_prices_daily s using (ticker, price_date)
      where p.ticker = %(t)s and p.adj_close_eur > 0
        and date_trunc('month', p.price_date) = (select mon from last)) as avg_traded_value_eur_1m,
    (select trailing_pe::float8 from public_staging.stg_fundamentals f
      where f.ticker = %(t)s and f.snapshot_date <= (select dt from last)
      order by f.snapshot_date desc limit 1) as pe_ratio,
    (select dividend_yield::float8 from public_staging.stg_fundamentals f
      where f.ticker = %(t)s and f.snapshot_date <= (select dt from last)
      order by f.snapshot_date desc limit 1) as dividend_yield,
    (select profit_margins::float8 from public_staging.stg_fundamentals f
      where f.ticker = %(t)s and f.snapshot_date <= (select dt from last)
      order by f.snapshot_date desc limit 1) as net_margin,
    (select debt_to_equity_pct::float8 / 100 from public_staging.stg_fundamentals f
      where f.ticker = %(t)s and f.snapshot_date <= (select dt from last)
      order by f.snapshot_date desc limit 1) as debt_to_equity,
    (select expense_ratio::float8 from public.dim_asset where ticker = %(t)s) as expense_ratio
"""


def _manual(ticker):
    import psycopg2
    import psycopg2.extras

    with psycopg2.connect(os.environ["DATABASE_URL"]) as conn:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(MANUAL_SQL, {"t": ticker})
        row = dict(cur.fetchone())
    assert row["n_returns"] == 36, f"{ticker}: incomplete 3-year history"
    row["calmar_3y"] = row["return_ann_3y"] / abs(row["max_drawdown_3y"])
    return row


def _mf(metrics, ticker, day, tmp_path):
    out = tmp_path / f"{ticker}.csv"
    env = dict(os.environ)
    if "DBT_PROFILES_DIR" not in env and (Path.home() / ".dbt" / "profiles.yml").exists():
        env["DBT_PROFILES_DIR"] = str(Path.home() / ".dbt")
    cmd = [
        _mf_path(), "query",
        "--metrics", ",".join(metrics),
        "--group-by", "asset,metric_time__day",
        "--where", f"{{{{ Entity('asset') }}}} = '{ticker}'",
        "--where", f"{{{{ TimeDimension('metric_time', 'day') }}}} = '{day}'",
        "--csv", str(out),
    ]
    res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    assert res.returncode == 0 and out.exists(), res.stdout[-2000:] + res.stderr[-2000:]
    rows = list(csv.DictReader(out.open()))
    assert len(rows) == 1, f"{ticker}: expected one row, got {len(rows)}"
    return rows[0]


def _close(a, b):
    if b is None:
        return a in ("", None)
    return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-9)


@neon
@pytest.mark.parametrize("ticker", STOCKS)
def test_stock_default_metrics_match_manual_sql(ticker, tmp_path):
    ref = _manual(ticker)
    metrics = DEFAULT_METRICS + FUNDAMENTAL_METRICS
    got = _mf(metrics, ticker, ref["dt"], tmp_path)
    bad = {m: (got[m], ref[m]) for m in metrics if not _close(got[m], ref[m])}
    assert not bad, f"{ticker}: mf vs manual SQL differ: {bad}"
    assert ref["pe_ratio"] is not None  # the as-of join found a snapshot


@neon
def test_etf_expense_ratio_and_return_match_manual_sql(tmp_path):
    ref = _manual(ETF)
    metrics = ["expense_ratio", "return_ann_3y", "volatility_ann_3y", "max_drawdown_3y"]
    got = _mf(metrics, ETF, ref["dt"], tmp_path)
    bad = {m: (got[m], ref[m]) for m in metrics if not _close(got[m], ref[m])}
    assert not bad, f"{ETF}: mf vs manual SQL differ: {bad}"
    assert ref["expense_ratio"] is not None

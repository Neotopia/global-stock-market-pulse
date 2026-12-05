"""Expected answers, computed on the frozen eval_snapshot schema (plain SQL).

For an expected query_metrics call, `expected_sql` builds the equivalent SQL at the
snapshot's latest month-end: one row per asset (or per group, as an unweighted mean,
like MetricFlow's `agg: average`), the same filters, order and limit. Null values are
dropped before ranking, as `mf query` returns them last and the agent should not rank
on them.

    python -m eval.expected --out eval/results/<date>/expected.json   # needs eval_snapshot

`compare_rows` checks the rows a run got against the expected rows (relative 1e-6).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

FUNDAMENTALS = {"pe_ratio", "dividend_yield", "net_margin", "debt_to_equity"}
DIMENSIONS = {"asset": "a.ticker", "sector": "a.sector", "industry": "a.industry", "country": "a.country", "asset_type": "a.asset_type",
              "legal_country": "a.legal_country", "pea_eligible": "a.pea_eligible", "name": "a.name"}
SCHEMA = "eval_snapshot"


def _metric_col(metric: str) -> str:
    return f"f.{metric}" if metric in FUNDAMENTALS else f"m.{metric}"


def _sql_literal(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def expected_sql(call: dict) -> tuple[str, list[str]]:
    """Return (sql, column names). Only identifiers from fixed lists reach the SQL."""
    from eval.scoring import norm_filters, norm_group_by, norm_order

    metrics = list(call["metrics"])
    for m in metrics:
        if not m.replace("_", "").isalnum():
            raise ValueError(f"bad metric name {m!r}")
    groups = sorted(norm_group_by(call.get("group_by")))
    for g in groups:
        if g not in DIMENSIONS:
            raise ValueError(f"unsupported group_by {g!r}")
    per_asset = groups == ["asset"]
    agg = (lambda e: e) if per_asset else (lambda e: f"avg({e})")
    select = [f"{DIMENSIONS[g]} as {g}" for g in groups]
    select += [f"{agg(_metric_col(m))} as {m}" for m in metrics]
    where = [f"m.metric_date = (select max(metric_date) from {SCHEMA}.sem_asset_month)"]
    where += [f"{_metric_col(m)} is not null" for m in metrics]
    for dim, op, values in sorted(norm_filters(call.get("filters"))):
        if dim not in DIMENSIONS or op != "in":
            raise ValueError(f"unsupported filter {dim} {op}")
        where.append(f"{DIMENSIONS[dim]} in ({', '.join(_sql_literal(v) for v in values)})")
    sql = (
        f"select {', '.join(select)}\nfrom {SCHEMA}.sem_asset_month m\n"
        f"join {SCHEMA}.dim_asset a on a.ticker = m.ticker\n"
        f"left join {SCHEMA}.sem_fundamentals_asof f on f.asset_month_id = m.asset_month_id\n"
        f"where {' and '.join(where)}"
    )
    if not per_asset and groups:
        sql += f"\ngroup by {', '.join(DIMENSIONS[g] for g in groups)}"
    order = norm_order(call.get("order_by"))
    order_sql = [f"{f} {'desc' if d else 'asc'}" for f, d in order if f in metrics]
    order_sql.append(groups[0] if groups else "1")
    sql += f"\norder by {', '.join(order_sql)}"
    if call.get("limit"):
        sql += f"\nlimit {int(call['limit'])}"
    return sql, groups + metrics


def compare_rows(got: list[dict], expected: list[dict], key: str = "asset", rel: float = 1e-6) -> bool:
    if len(got) != len(expected):
        return False
    for g, e in zip(got, expected):
        if key in e and str(g.get(key)) != str(e[key]):
            return False
        for col, ev in e.items():
            if col == key or not isinstance(ev, (int, float)):
                continue
            gv = g.get(col)
            if not isinstance(gv, (int, float)) or not math.isclose(gv, ev, rel_tol=rel, abs_tol=1e-12):
                return False
    return True


def main(argv: list[str] | None = None) -> int:
    from eval.generate import load_questions
    from eval.snapshot import _env

    p = argparse.ArgumentParser(description="compute expected answers on eval_snapshot (read-only)")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args(argv)
    import psycopg2

    conn = psycopg2.connect(_env("READONLY_DATABASE_URL"))
    conn.set_session(readonly=True)
    out = {}
    with conn.cursor() as cur:
        for q in load_questions():
            if q["expected_answer"]["kind"] not in ("value", "ranking") or q["expected_call"]["tool"] != "query_metrics":
                continue
            sql, cols = expected_sql(q["expected_call"])
            cur.execute(sql)
            out[q["id"]] = [dict(zip(cols, (float(v) if hasattr(v, "is_finite") else v for v in r)))
                            for r in cur.fetchall()]
    conn.close()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1, default=str))
    print(f"{len(out)} expected answers written to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""query_metrics: argument validation, MetricFlow filter building, ranking envelope.

Pure logic; the database call is injected so it can be tested offline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from mcp_server import catalog, rules

MAX_METRICS = 10
MAX_LIMIT = 100
DEFAULT_LIMIT = 20
FETCH_CAP = 5000  # rows fetched before nulls are dropped and the limit applied
DATE_RX = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VALUE_RX = re.compile(r"^[\w .,&'()/-]{1,80}$", re.UNICODE)

FIELD_MESSAGES = {  # per-metric quality messages from seeds/data_quality_messages.csv
    "dividend_yield": "Estimate from Yahoo Finance based on recent dividends; may differ from the dividend actually paid.",
    "pe_ratio": "P/E computed by Yahoo Finance over the last 12 months; definition not published.",
    "expense_ratio": "Current value only (not historised), from the issuer's document.",
}
NON_EUR = {"pe_ratio", "dividend_yield", "net_margin", "debt_to_equity", "expense_ratio"}


class ValidationError(ValueError):
    """Bad arguments: the message is returned to the agent as is."""


@dataclass
class QuerySpec:
    metrics: list[str]
    group_by: list[str]
    filters: list[dict]
    order_by: list[str]
    limit: int
    where: list[str] = field(default_factory=list)
    has_time: bool = False


def _quote(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    s = str(value)
    if not VALUE_RX.match(s) or "{{" in s or "}}" in s:
        raise ValidationError(f"Filter value not allowed: {s!r}")
    return "'" + s.replace("'", "''") + "'"


def _ref(dimension: str) -> str:
    kind = catalog.DIMENSIONS[dimension][0]
    if kind == "entity":
        return "{{ Entity('asset') }}"
    if kind == "time":
        return "{{ TimeDimension('metric_time', 'day') }}"
    return "{{ Dimension('" + dimension + "') }}"


def build_where(f: dict) -> str:
    if not isinstance(f, dict) or not {"dimension", "op", "value"} <= set(f):
        raise ValidationError("Each filter is {dimension, op, value}.")
    dim, op, value = f["dimension"], str(f["op"]).lower(), f["value"]
    if dim not in catalog.DIMENSIONS:
        raise ValidationError(f"Unknown dimension {dim!r}. See list_dimensions.")
    kind, _, ops = catalog.DIMENSIONS[dim]
    if op not in ops:
        raise ValidationError(f"Operator {op!r} not allowed on {dim}; allowed: {list(ops)}.")
    if dim == "asset__pea_eligible":
        if isinstance(value, str) and value.lower() in ("true", "false"):
            value = value.lower() == "true"
        if not isinstance(value, bool):
            raise ValidationError("asset__pea_eligible takes true or false.")
    if kind == "time" and not (isinstance(value, str) and DATE_RX.match(value)):
        raise ValidationError("metric_time__day takes a YYYY-MM-DD date.")
    if op == "in":
        if not isinstance(value, list) or not value or len(value) > 50:
            raise ValidationError("'in' takes a list of 1 to 50 values.")
        return f"{_ref(dim)} IN ({', '.join(_quote(v) for v in value)})"
    return f"{_ref(dim)} {op} {_quote(value)}"


def validate(metrics, group_by=None, filters=None, order_by=None, limit=None) -> QuerySpec:
    known = catalog.metrics()
    metrics = list(metrics or [])
    if not metrics or len(metrics) > MAX_METRICS:
        raise ValidationError(f"Give 1 to {MAX_METRICS} metrics.")
    unknown = [m for m in metrics if m not in known]
    if unknown:
        raise ValidationError(f"Unknown metrics {unknown}. See list_metrics.")
    group_by = list(group_by or [])
    bad = [g for g in group_by if g not in catalog.DIMENSIONS]
    if bad:
        raise ValidationError(f"Unknown group_by {bad}. See list_dimensions.")
    filters = list(filters or [])
    where = [build_where(f) for f in filters]
    order_by = list(order_by or [])
    for o in order_by:
        if o.lstrip("-") not in set(metrics) | set(group_by):
            raise ValidationError(f"order_by {o!r} must be one of the queried metrics or group_by items.")
    if limit is None:
        limit = DEFAULT_LIMIT
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise ValidationError(f"limit must be an integer from 1 to {MAX_LIMIT}.")
    has_time = "metric_time__day" in group_by or any(f["dimension"] == "metric_time__day" for f in filters)
    return QuerySpec(metrics, group_by, filters, order_by, limit, where, has_time)


def with_default_date(spec: QuerySpec, latest_date: str | None) -> str | None:
    """Pin the latest month-end when the caller gave no date; returns the as-of date."""
    if spec.has_time:
        dates = [f["value"] for f in spec.filters if f["dimension"] == "metric_time__day" and f["op"] == "="]
        return dates[0] if dates else None
    if latest_date:
        spec.where.append(build_where({"dimension": "metric_time__day", "op": "=", "value": latest_date}))
    return latest_date


def post_process(spec: QuerySpec, rows: list[dict]) -> tuple[list[dict], int]:
    """Drop rows whose ranking criterion is null, then apply the limit."""
    excluded = 0
    if spec.order_by:
        crit = spec.order_by[0].lstrip("-")
        kept = [r for r in rows if r.get(crit) is not None]
        excluded = len(rows) - len(kept)
        rows = kept
    return rows[: spec.limit], excluded


def _universe(filters: list[dict]) -> str:
    parts = [f"{f['dimension']} {f['op']} {f['value']}" for f in filters if f["dimension"] != "metric_time__day"]
    return " AND ".join(parts) if parts else "all assets (no filter: stocks, ETFs and indices)"


def envelope(spec: QuerySpec, rows: list[dict], as_of: str | None, excluded_nulls: int) -> dict:
    known = catalog.metrics()
    params = {
        m: {
            "window_years": known[m]["window_years"],
            "risk_free": known[m]["risk_free"],
            "frequency": known[m]["frequency"],
            "currency": None if m in NON_EUR else rules.REPORTING_CURRENCY,
        }
        for m in spec.metrics
    }
    messages = []
    if any((known[m]["window_years"] or 0) >= 3 for m in spec.metrics):
        messages.append(rules.SURVIVORSHIP_MESSAGE)
    messages += [FIELD_MESSAGES[m] for m in spec.metrics if m in FIELD_MESSAGES]
    if spec.group_by and "asset" not in spec.group_by:
        messages.append("Grouped above asset: each value is an unweighted mean across assets.")
    if excluded_nulls:
        messages.append(f"{excluded_nulls} row(s) without a value for the criterion were left out of the ranking.")
    out = {
        "rows": rows,
        "row_count": len(rows),
        "as_of": as_of,
        "universe": _universe(spec.filters),
        "parameters": params,
        "quality_messages": messages,
        "is_ranking": bool(spec.order_by),
    }
    if spec.order_by:
        o = spec.order_by[0]
        out["criterion"] = {
            "metric": o.lstrip("-"),
            "direction": "descending" if o.startswith("-") else "ascending",
            "then_by": spec.order_by[1:],
        }
        out["disclaimer"] = dict(rules.DISCLAIMER)
        out["instruction"] = (
            "State the criterion and parameters, repeat the quality messages, and close the "
            "answer with the disclaimer in the user's language, verbatim. Do not advise."
        )
    return out


def run(backend, metrics, group_by=None, filters=None, order_by=None, limit=None) -> dict:
    spec = validate(metrics, group_by, filters, order_by, limit)
    latest = None if spec.has_time else backend.latest_metric_date()
    as_of = with_default_date(spec, latest)
    fetch_limit = FETCH_CAP if spec.order_by else spec.limit
    rows = backend.query(spec.metrics, spec.group_by, spec.where, spec.order_by, fetch_limit)
    rows, excluded = post_process(spec, rows)
    return envelope(spec, rows, as_of, excluded)

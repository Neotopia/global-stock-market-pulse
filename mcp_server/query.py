"""query_metrics: argument validation, MetricFlow filter building, ranking envelope.

Pure logic; the database call is injected so it can be tested offline.
"""

from __future__ import annotations

import datetime as dt
import difflib
import re
from dataclasses import dataclass, field

from mcp_server import catalog, resolve, rules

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
DEFAULT_UNIVERSE_FILTERS = [
    {"dimension": "asset__pea_eligible", "op": "=", "value": True},
    {"dimension": "asset__asset_type", "op": "!=", "value": "index"},
]
DEFAULT_UNIVERSE_LABEL = "PEA-eligible stocks and ETFs, indices excluded (default universe)"
# A filter on any of these is an explicit universe: the default is not added.
UNIVERSE_DIMENSIONS = {"asset", "asset__pea_eligible", "asset__asset_type"}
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
    default_universe: bool = False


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
    default_universe = not any(f["dimension"] in UNIVERSE_DIMENSIONS for f in filters)
    if default_universe:
        where += [build_where(f) for f in DEFAULT_UNIVERSE_FILTERS]
    order_by = list(order_by or [])
    for o in order_by:
        if o.lstrip("-") not in set(metrics) | set(group_by):
            raise ValidationError(f"order_by {o!r} must be one of the queried metrics or group_by items.")
    if order_by and "asset" in group_by and not any(o.lstrip("-") == "asset" for o in order_by):
        order_by.append("asset")  # deterministic tie-break, reported in criterion.then_by
    if limit is None:
        limit = DEFAULT_LIMIT
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= MAX_LIMIT:
        raise ValidationError(f"limit must be an integer from 1 to {MAX_LIMIT}.")
    has_time = "metric_time__day" in group_by or any(f["dimension"] == "metric_time__day" for f in filters)
    return QuerySpec(metrics, group_by, filters, order_by, limit, where, has_time, default_universe)


def month_start(today: dt.date) -> str:
    return today.replace(day=1).isoformat()


def latest_complete_month_end(dates: list[str], today: dt.date) -> str | None:
    """Latest date before the current month: the last complete month-end.

    Month-ends are the last trading day of the month (2026-10-30), so they are not
    found by calendar; a row dated in the current month is a partial month.
    """
    done = [d[:10] for d in dates if d and d[:10] < month_start(today)]
    return max(done) if done else None


def with_default_date(spec: QuerySpec, latest_date: str | None) -> str | None:
    """Keep the month of the latest month-end when the caller gave no date; returns the as-of date.

    The whole month, not one day: exchanges do not all close on the same last day
    (2025-12-30 in Frankfurt, 2025-12-31 in Paris). The models hold one row per asset and
    month, so each asset keeps its own month-end and nothing is averaged over dates."""
    if spec.has_time:
        dates = [f["value"] for f in spec.filters if f["dimension"] == "metric_time__day" and f["op"] == "="]
        return dates[0] if dates else None
    if latest_date:
        first = dt.date.fromisoformat(latest_date).replace(day=1)
        following = (first + dt.timedelta(days=32)).replace(day=1)
        spec.where += [build_where({"dimension": "metric_time__day", "op": op, "value": day.isoformat()})
                       for op, day in ((">=", first), ("<", following))]
    return latest_date


def own_dates(rows: list[dict], as_of: str) -> tuple[list[dict], str, list[str]]:
    """Take the date off rows fetched per asset. Returns the rows, the latest of their
    dates, and a message naming the assets whose month-end is earlier."""
    dates = [str(r.get("metric_time__day") or as_of)[:10] for r in rows]
    as_of = max(dates, default=as_of)
    earlier = [f"{r.get('asset')} ({d})" for r, d in zip(rows, dates) if d < as_of]
    rows = [{k: v for k, v in r.items() if k != "metric_time__day"} for r in rows]
    if not earlier:
        return rows, as_of, []
    shown = ", ".join(earlier[:10]) + (f" and {len(earlier) - 10} more" if len(earlier) > 10 else "")
    return rows, as_of, [f"Last price of the month earlier than {as_of} for: {shown}."]


def period(spec: QuerySpec, rows: list[dict], as_of: str | None) -> dict | None:
    """Date range of a time-series query: from the filters, else from the rows."""
    if not spec.has_time or as_of:
        return None
    lo = [f["value"] for f in spec.filters if f["dimension"] == "metric_time__day" and f["op"] in (">=", ">")]
    hi = [f["value"] for f in spec.filters if f["dimension"] == "metric_time__day" and f["op"] in ("<=", "<")]
    seen = sorted(str(r["metric_time__day"])[:10] for r in rows if r.get("metric_time__day"))
    start = max(lo) if lo else (seen[0] if seen else None)
    end = min(hi) if hi else (seen[-1] if seen else None)
    return {"from": start, "to": end} if start or end else None


def _close(value: str, candidates: list[str], n: int = 5) -> list[str]:
    by_key = {c.casefold(): c for c in candidates if c}
    v = value.casefold()
    hits = [c for k, c in by_key.items() if v in k or k in v]
    hits += [by_key[k] for k in difflib.get_close_matches(v, by_key, n=n, cutoff=0.6) if by_key[k] not in hits]
    return hits[:n]


def no_match_messages(spec: QuerySpec, assets: list[dict] | None) -> list[str]:
    """When nothing matched, say which asset or name filter found nothing, with close names."""
    out = []
    for f in spec.filters:
        if f["dimension"] not in ("asset", "asset__name"):
            continue
        key = "ticker" if f["dimension"] == "asset" else "name"
        pool = [a[key] for a in assets or []]
        values = f["value"] if isinstance(f["value"], list) else [f["value"]]
        known = {p.casefold() for p in pool}
        for v in values:
            if pool and str(v).casefold() in known and str(v) in pool:
                continue
            close = _close(str(v), pool) if pool else []
            hint = f" Close {key}s: {close}." if close else ""
            if key == "name":
                hint += " Names are matched exactly as in the index composition (often upper case); a ticker filter (asset) is safer."
            else:
                hint += " The universe is STOXX 600 stocks and PEA ETFs (Yahoo tickers such as AIR.PA)."
            out.append(f"No asset matched {f['dimension']} = {v!r}.{hint}")
    if not out:
        out.append("No row matched the filters. Check the values with get_asset_profile or list_dimensions.")
    return out


def post_process(spec: QuerySpec, rows: list[dict]) -> tuple[list[dict], int]:
    """Drop rows whose ranking criterion is null, then apply the limit."""
    excluded = 0
    if spec.order_by:
        crit = spec.order_by[0].lstrip("-")
        kept = [r for r in rows if r.get(crit) is not None]
        excluded = len(rows) - len(kept)
        rows = kept
    return rows[: spec.limit], excluded


def _universe(spec: QuerySpec) -> str:
    parts = [f"{f['dimension']} {f['op']} {f['value']}" for f in spec.filters if f["dimension"] != "metric_time__day"]
    if spec.default_universe:
        return " AND ".join([DEFAULT_UNIVERSE_LABEL, *parts])
    return " AND ".join(parts)


def missing_value_messages(spec: QuerySpec, rows: list[dict]) -> list[str]:
    known = catalog.metrics()
    out = []
    for m in spec.metrics:
        n = sum(1 for r in rows if m in r and r[m] is None)
        if not n:
            continue
        w = known[m]["window_years"]
        why = f"history shorter than the {w}-year window, or no data" if w else "no data from the source"
        out.append(f"missing: {n} value(s) of {m} are null ({why}).")
    return out


def envelope(spec: QuerySpec, rows: list[dict], as_of: str | None, excluded_nulls: int,
             today: dt.date | None = None, extra_messages: list[str] | None = None) -> dict:
    today = today or dt.date.today()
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
    messages += missing_value_messages(spec, rows)
    rng = period(spec, rows, as_of)
    dates = [as_of] if as_of else [str(r["metric_time__day"])[:10] for r in rows if r.get("metric_time__day")]
    partial = sorted({d for d in dates if d >= month_start(today)})
    if partial:
        messages.append(f"Partial month: values dated {', '.join(partial)} are not a month-end (month in progress).")
    messages += extra_messages or []
    out = {
        "rows": rows,
        "row_count": len(rows),
        "as_of": as_of if as_of or not rng else f"{rng['from']} to {rng['to']}",
        "period": rng,
        "universe": _universe(spec),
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
        out["disclaimer"] = rules.disclaimer_for(spec.metrics)
        out["instruction"] = (
            "State the criterion and parameters, repeat the quality messages, and close the "
            "answer with the disclaimer in the user's language, verbatim. Do not advise."
        )
    return out


NAME_DIMENSIONS = ("asset", "asset__name")


def _stop(res: dict) -> dict:
    return {
        "status": "ambiguous_name" if res["status"] == "ambiguous" else "unknown_name",
        "rows": [], "row_count": 0,
        "candidates": res.get("candidates") or res.get("close") or [],
        "message": resolve.message(res),
    }


def resolve_filters(filters, assets: list[dict]) -> tuple[list[dict], list[str], dict | None]:
    """Turn names, short names and misspellings in asset / asset__name filters into
    ticker filters. Returns (filters, messages, stop): `stop` is set when a value is
    ambiguous or unknown, and is returned to the agent instead of querying."""
    tickers = {a["ticker"] for a in assets}
    names = {a.get("name") for a in assets}
    out, messages = [], []
    for f in filters or []:
        if not isinstance(f, dict) or f.get("dimension") not in NAME_DIMENSIONS:
            out.append(f)
            continue
        values = f.get("value") if isinstance(f.get("value"), list) else [f.get("value")]
        resolved = []
        for v in values:
            if f["dimension"] == "asset" and v in tickers or f["dimension"] == "asset__name" and v in names:
                resolved.append(v if f["dimension"] == "asset" else next(a["ticker"] for a in assets if a.get("name") == v))
                continue
            res = resolve.resolve(str(v), assets)
            if res["status"] == "none" and len(values) > 1:
                messages.append(resolve.message(res))  # one unknown value in a list: dropped, said
                continue
            if res["status"] != "match":
                return out, messages, _stop(res)
            resolved.append(res["ticker"])
            messages.append(resolve.message(res))
        if not resolved:
            return out, messages, _stop(res)
        value = resolved if isinstance(f.get("value"), list) else resolved[0]
        out.append({"dimension": "asset", "op": f.get("op"), "value": value})
    return out, messages, None


INDUSTRY_DIMENSION = "asset__industry"


def industry_key(text) -> str:
    """'Aerospace & Defense', 'aerospace and defense', 'AEROSPACE-DEFENSE' -> one key."""
    return " ".join(w for w in resolve.fold(text).split() if w != "and")


def resolve_industries(filters, known: list[str]) -> tuple[list[dict], list[str], dict | None]:
    """Map asset__industry values onto the stored spelling (case, accents, '&' vs 'and',
    punctuation ignored). Returns (filters, messages, stop): `stop` is set when a value
    matches no industry, with the closest industries as candidates."""
    by_key = {industry_key(k): k for k in known}
    out, messages = [], []
    for f in filters or []:
        if not isinstance(f, dict) or f.get("dimension") != INDUSTRY_DIMENSION:
            out.append(f)
            continue
        values = f.get("value") if isinstance(f.get("value"), list) else [f.get("value")]
        mapped = []
        for v in values:
            hit = by_key.get(industry_key(v)) if isinstance(v, str) else None
            if hit is None:
                close = difflib.get_close_matches(industry_key(v), list(by_key), n=resolve.MAX_CANDIDATES, cutoff=0.6)
                return out, messages, {
                    "status": "unknown_industry", "rows": [], "row_count": 0,
                    "candidates": [by_key[c] for c in close],
                    "message": f"No industry matched {v!r}."
                               + (" Close industries: " + ", ".join(by_key[c] for c in close) + "." if close else
                                  " See the industry values with get_asset_profile."),
                }
            if hit != v:
                messages.append(f"Industry {v!r} read as {hit!r}.")
            mapped.append(hit)
        out.append({**f, "value": mapped if isinstance(f.get("value"), list) else mapped[0]})
    return out, messages, None


def run(backend, metrics, group_by=None, filters=None, order_by=None, limit=None,
        today: dt.date | None = None) -> dict:
    today = today or dt.date.today()
    names_messages: list[str] = []
    if any(isinstance(f, dict) and f.get("dimension") in NAME_DIMENSIONS for f in filters or []):
        validate(metrics, group_by, None, order_by, limit)  # bad metrics fail before any lookup
        filters, names_messages, stop = resolve_filters(filters, backend.asset_names())
        if stop is not None:
            return stop
    industry_messages: list[str] = []
    if any(isinstance(f, dict) and f.get("dimension") == INDUSTRY_DIMENSION for f in filters or []):
        validate(metrics, group_by, None, order_by, limit)
        filters, industry_messages, stop = resolve_industries(filters, backend.industry_values())
        if stop is not None:
            return stop
    spec = validate(metrics, group_by, filters, order_by, limit)
    latest = None
    if not spec.has_time:
        latest = latest_complete_month_end(backend.recent_metric_dates(month_start(today)), today)
        if latest is None:  # without a date, MetricFlow would average every date in the history
            raise ValidationError("No complete month-end is available, so no value can be given.")
    as_of = with_default_date(spec, latest)
    fetch_limit = FETCH_CAP if spec.order_by else spec.limit
    per_asset = not spec.has_time and "asset" in spec.group_by
    # One row per asset and month: adding the date changes no value, and tells each asset's month-end.
    group = [*spec.group_by, "metric_time__day"] if per_asset else spec.group_by
    rows = backend.query(spec.metrics, group, spec.where, spec.order_by, fetch_limit)
    rows, excluded = post_process(spec, rows)
    extra = []
    if per_asset:
        rows, as_of, extra = own_dates(rows, as_of)
    if not rows and not excluded:
        asset_filter = any(f["dimension"] in ("asset", "asset__name") for f in spec.filters)
        extra += no_match_messages(spec, backend.asset_names() if asset_filter else None)
    out = envelope(spec, rows, as_of, excluded, today, names_messages + industry_messages + extra)
    if names_messages:
        out["resolved_names"] = names_messages
        out["resolved_filters"] = spec.filters  # what ran: logged as the query's filters
    if industry_messages:
        out["resolved_industries"] = industry_messages
        out["resolved_filters"] = spec.filters
    return out

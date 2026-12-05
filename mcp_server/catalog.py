"""Metric and dimension catalogue, read from the repo (no database).

Metrics: models/semantic/_semantic.yml. Explanations: docs/metrics.md, whose
definition table uses patterns such as `sharpe_Ny[_rf0]`.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SEMANTIC_YML = ROOT / "models" / "semantic" / "_semantic.yml"
METRICS_MD = ROOT / "docs" / "metrics.md"

# Dimensions exposed to the agent: name -> (MetricFlow reference kind, description, operators)
DIMENSIONS = {
    "asset": ("entity", "Ticker (Yahoo Finance). Group by it to rank assets.", ("=", "!=", "in")),
    "asset__name": ("dimension", "Asset name.", ("=", "in")),
    "asset__asset_type": ("dimension", "stock | etf | index.", ("=", "!=", "in")),
    "asset__sector": ("dimension", "Sector from the index composition (GICS-like names).", ("=", "!=", "in")),
    "asset__industry": ("dimension", "Industry from Yahoo Finance (e.g. 'Aerospace & Defense'), finer than sector; "
                        "stocks only. Values are matched ignoring case and '&' vs 'and'.", ("=", "!=", "in")),
    "asset__country": ("dimension", "Country in the index composition (full English name).", ("=", "!=", "in")),
    "asset__legal_country": ("dimension", "GLEIF legal country, ISO alpha-2.", ("=", "!=", "in")),
    "asset__pea_eligible": ("dimension", "PEA status: true or false.", ("=",)),
    "metric_time__day": ("time", "Month-end date of the values (YYYY-MM-DD). Default: latest.", ("=", ">=", "<=", ">", "<")),
}


@functools.lru_cache(maxsize=1)
def metrics() -> dict[str, dict]:
    raw = yaml.safe_load(SEMANTIC_YML.read_text())["metrics"]
    out = {}
    for m in raw:
        meta = (m.get("config") or {}).get("meta") or {}
        out[m["name"]] = {
            "name": m["name"],
            "label": m.get("label"),
            "description": m.get("description"),
            "window_years": meta.get("window_years"),
            "frequency": meta.get("frequency"),
            "risk_free": meta.get("risk_free"),
            "is_default_variant": bool(meta.get("is_default_variant")),
            "quality_message": meta.get("quality_message"),
        }
    return out


def family(name: str) -> str:
    """return_ann_3y -> return_ann; sharpe_1y_rf0 -> sharpe; pe_ratio -> pe_ratio."""
    return re.sub(r"_\d+y(_rf0)?$", "", name)


def list_metrics() -> list[dict]:
    families: dict[str, dict] = {}
    for m in metrics().values():
        f = families.setdefault(family(m["name"]), {"family": family(m["name"]), "variants": [], "default": None})
        f["variants"].append({k: m[k] for k in ("name", "label", "window_years", "risk_free", "frequency")})
        if m["is_default_variant"] and (f["default"] is None or m["window_years"] == 3):
            f["default"] = m["name"]
    for f in families.values():
        f["default"] = f["default"] or f["variants"][0]["name"]
    return list(families.values())


def list_dimensions() -> list[dict]:
    return [{"name": n, "kind": k, "description": d, "operators": list(ops)} for n, (k, d, ops) in DIMENSIONS.items()]


def _pattern_matches(pattern: str, name: str) -> bool:
    rx = re.escape(pattern).replace("N", r"\d+").replace(r"\[_rf0\]", r"(_rf0)?")
    return re.fullmatch(rx, name) is not None


@functools.lru_cache(maxsize=1)
def _definition_rows() -> list[tuple[str, str, str]]:
    rows = []
    for line in METRICS_MD.read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("`"):
            rows.append((cells[0].strip("`"), cells[1], cells[2]))
    return rows


def _section(title: str) -> str:
    text = METRICS_MD.read_text()
    m = re.search(rf"^#+ {re.escape(title)}\n(.*?)(?=^#+ )", text, re.S | re.M)
    return m.group(1).strip() if m else ""


def explain_metric(name: str) -> dict | None:
    meta = metrics().get(name)
    if meta is None:
        return None
    formula = notes = None
    for pattern, f, n in _definition_rows():
        if _pattern_matches(pattern, name):
            formula, notes = f, n
            break
    return {
        **meta,
        "formula": formula,
        "notes": notes,
        "currency": "EUR" if name not in ("pe_ratio", "net_margin", "debt_to_equity", "dividend_yield", "expense_ratio") else None,
        "parameters": _section("Parameters and named variants"),
        "limits": _section("Limits and biases"),
        "source": "project metric documentation",
    }

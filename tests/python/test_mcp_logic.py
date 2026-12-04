"""L6a MCP server: pure logic, no network (validation, envelope, modes, log, profile)."""

import datetime as dt
import json

import pytest

from mcp_server import calllog, catalog, query, rules, store


# ── catalogue ───────────────────────────────────────────────────────────────
def test_catalogue_lists_30_metrics_with_defaults():
    assert len(catalog.metrics()) == 30
    fams = {f["family"]: f for f in catalog.list_metrics()}
    assert fams["sharpe"]["default"] == "sharpe_3y"
    assert fams["return_ann"]["default"] == "return_ann_3y"
    assert {v["name"] for v in fams["sortino"]["variants"]} >= {"sortino_1y", "sortino_5y_rf0"}


def test_explain_metric_reads_docs():
    info = catalog.explain_metric("sortino_5y_rf0")
    assert "min(r_m" in info["formula"]
    assert "Survivorship" in info["limits"]
    assert info["currency"] == "EUR"
    assert catalog.explain_metric("pe_ratio")["currency"] is None
    assert catalog.explain_metric("nope") is None


# ── validation ──────────────────────────────────────────────────────────────
def test_validate_accepts_a_ranking():
    spec = query.validate(["sharpe_3y"], ["asset"], [{"dimension": "asset__pea_eligible", "op": "=", "value": "true"}],
                          ["-sharpe_3y"], 10)
    assert spec.where == ["{{ Dimension('asset__pea_eligible') }} = true"]
    assert not spec.has_time


@pytest.mark.parametrize("kwargs, msg", [
    ({"metrics": []}, "1 to"),
    ({"metrics": ["bogus"]}, "Unknown metrics"),
    ({"metrics": ["sharpe_3y"], "group_by": ["isin"]}, "Unknown group_by"),
    ({"metrics": ["sharpe_3y"], "order_by": ["-pe_ratio"]}, "order_by"),
    ({"metrics": ["sharpe_3y"], "limit": 0}, "limit"),
    ({"metrics": ["sharpe_3y"], "limit": 1000}, "limit"),
    ({"metrics": ["sharpe_3y"], "filters": [{"dimension": "asset__sector", "op": "like", "value": "x"}]}, "Operator"),
    ({"metrics": ["sharpe_3y"], "filters": [{"dimension": "asset", "op": "=", "value": "x'); drop table t;--"}]}, "not allowed"),
    ({"metrics": ["sharpe_3y"], "filters": [{"dimension": "asset", "op": "=", "value": "{{ Entity('x') }}"}]}, "not allowed"),
    ({"metrics": ["sharpe_3y"], "filters": [{"dimension": "metric_time__day", "op": "=", "value": "last week"}]}, "YYYY-MM-DD"),
    ({"metrics": ["sharpe_3y"], "filters": [{"dimension": "asset__pea_eligible", "op": "=", "value": "maybe"}]}, "true or false"),
    ({"metrics": ["sharpe_3y"], "filters": [{"dimension": "asset", "value": "AIR.PA"}]}, "{dimension, op, value}"),
])
def test_validate_rejects(kwargs, msg):
    with pytest.raises(query.ValidationError, match=msg if msg[0] != "{" else r"\{dimension"):
        query.validate(**kwargs)


def test_in_filter_and_quote_escaping():
    w = query.build_where({"dimension": "asset__sector", "op": "in", "value": ["Health Care", "Consumer's"]})
    assert w == "{{ Dimension('asset__sector') }} IN ('Health Care', 'Consumer''s')"


def test_default_date_is_pinned_only_without_time():
    spec = query.validate(["return_ann_1y"], ["asset"])
    assert query.with_default_date(spec, "2026-11-30") == "2026-11-30"
    assert spec.where[-1] == "{{ TimeDimension('metric_time', 'day') }} = '2026-11-30'"
    spec = query.validate(["return_ann_1y"], ["asset", "metric_time__day"])
    assert query.with_default_date(spec, "2026-11-30") is None and spec.where == []


# ── envelope ────────────────────────────────────────────────────────────────
class FakeBackend:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def latest_metric_date(self):
        return "2026-11-30"

    def query(self, metrics, group_by, where, order_by, limit):
        self.calls.append((metrics, group_by, where, order_by, limit))
        return self.rows


def test_ranking_envelope_has_criterion_parameters_quality_and_disclaimer():
    rows = [{"asset": "A", "sortino_3y": None}, {"asset": "B", "sortino_3y": 2.0}, {"asset": "C", "sortino_3y": 1.0}]
    be = FakeBackend(rows)
    out = query.run(be, ["sortino_3y"], ["asset"], [{"dimension": "asset__sector", "op": "=", "value": "Energy"}],
                    ["-sortino_3y"], 1)
    assert out["is_ranking"] and out["criterion"] == {"metric": "sortino_3y", "direction": "descending", "then_by": []}
    assert out["parameters"]["sortino_3y"] == {"window_years": 3, "risk_free": "estr", "frequency": "monthly", "currency": "EUR"}
    assert rules.SURVIVORSHIP_MESSAGE in out["quality_messages"]
    assert any("1 row(s) without a value" in m for m in out["quality_messages"])
    assert out["disclaimer"] == rules.DISCLAIMER and set(out["disclaimer"]) == {"fr", "en"}
    assert out["rows"] == [{"asset": "B", "sortino_3y": 2.0}]  # null dropped, limit applied after
    assert out["as_of"] == "2026-11-30" and out["universe"] == "asset__sector = Energy"
    assert be.calls[0][4] == query.FETCH_CAP  # over-fetch so nulls can be dropped


def test_non_ranking_has_no_disclaimer_and_1y_no_survivorship():
    out = query.run(FakeBackend([{"asset": "A", "return_ann_1y": 0.1}]), ["return_ann_1y"], ["asset"])
    assert not out["is_ranking"] and "disclaimer" not in out
    assert rules.SURVIVORSHIP_MESSAGE not in out["quality_messages"]


def test_grouped_above_asset_says_unweighted_mean():
    out = query.run(FakeBackend([]), ["dividend_yield"], ["asset__sector"], order_by=["-dividend_yield"])
    assert any("unweighted mean" in m for m in out["quality_messages"])
    assert any("Estimate from Yahoo" in m for m in out["quality_messages"])
    assert out["parameters"]["dividend_yield"]["currency"] is None


def test_disclaimer_drafts_carry_the_advice_boundary():
    assert "conseil en investissement" in rules.DISCLAIMER["fr"]
    assert "neither investment advice" in rules.DISCLAIMER["en"]
    assert rules.disclaimer("fr-FR") == rules.DISCLAIMER["fr"] and rules.disclaimer("de") == rules.DISCLAIMER["en"]


# ── rules in three places ───────────────────────────────────────────────────
def test_rules_appear_in_instructions_tools_and_prompt():
    for text in (rules.SERVER_INSTRUCTIONS, rules.DESKTOP_PROJECT_INSTRUCTIONS):
        assert "ADVICE BOUNDARY" in text and "Guided" in text and "Moderate" in text
    for name in rules.TOOL_DESCRIPTIONS:
        assert "never advise" in rules.tool_description(name)


# ── modes ───────────────────────────────────────────────────────────────────
def test_guided_asks_at_most_two_and_always_confirms():
    assert rules.needs_confirmation("guided") and not rules.needs_confirmation("moderate")
    assert rules.missing_fields("guided", {}) == ["criterion", "universe"]
    assert rules.missing_fields("guided", {"criterion": "x", "universe": "y"}) == ["window", "risk_measure"]


def test_moderate_asks_only_criterion_or_universe():
    assert rules.missing_fields("moderate", {"criterion": "x", "universe": "y"}) == []
    assert rules.missing_fields("moderate", {"universe": "y"}) == ["criterion"]
    assert rules.missing_fields("unknown-mode", {}) == ["criterion", "universe"]  # falls back to guided


def test_risk_measure_intent_wins_over_profile():
    assert rules.recommended_risk_measure("fell_least", "dynamic") == "max_drawdown"
    assert rules.recommended_risk_measure("most_stable", None) == "volatility"
    assert rules.recommended_risk_measure(None, "cautious") == "max_drawdown"
    assert rules.recommended_risk_measure(None, None) == "sortino"


# ── log writer ──────────────────────────────────────────────────────────────
def test_log_writer_contract(tmp_path):
    log = calllog.CallLogger(tmp_path)
    now = dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.UTC)
    args = {"metrics": ["sharpe_3y"], "group_by": ["asset"], "filters": None, "order_by": ["-sharpe_3y"], "limit": 60}
    rows = [{"asset": str(i), "sharpe_3y": i / 10} for i in range(60)]
    log.write(tool="query_metrics", arguments=args, ok=True, error=None, duration_ms=12.7,
              result=calllog.query_result(args, rows), now=now)
    log.write(tool="list_metrics", arguments={}, ok=False, error="boom", duration_ms=1, summary="x", now=now)
    lines = [json.loads(x) for x in (tmp_path / "2026-12-04.jsonl").read_text().splitlines()]
    assert set(lines[0]) == {"ts", "conversation_id", "tool", "arguments", "ok", "error", "duration_ms", "result", "summary"}
    assert lines[0]["ts"] == "2026-12-04T10:00:00.000Z" and lines[0]["duration_ms"] == 12
    r = lines[0]["result"]
    assert r["filters"] == [] and r["limit"] == 60 and len(r["rows"]) == 50 and r["rows"][0] == {"asset": "0", "sharpe_3y": 0.0}
    assert lines[1]["result"] is None and lines[1]["ok"] is False and lines[1]["error"] == "boom"


# ── profile store ───────────────────────────────────────────────────────────
def test_profile_store_defaults_roundtrip_and_sanitising(tmp_path):
    s = store.JsonProfileStore(tmp_path / "private" / "agent_profile.json")
    assert s.get() == store.DEFAULT_PROFILE and s.get()["mode"] == "guided"
    saved = s.save({"mode": "moderate", "risk_profile": "cautious", "display": {"decimals": 1, "junk": 1}, "x": 1})
    assert saved == {"mode": "moderate", "language": "auto", "display": {"decimals": 1, "percent": True},
                     "risk_profile": "cautious"}
    assert s.get() == saved
    s.save({"mode": "yolo", "risk_profile": "all-in"})
    assert s.get()["mode"] == "guided" and s.get()["risk_profile"] is None
    (tmp_path / "private" / "agent_profile.json").write_text("{not json")
    assert s.get() == store.DEFAULT_PROFILE


def test_private_profile_sql_is_not_run_anywhere():
    sql = (catalog.ROOT / "mcp_server" / "sql" / "private_profile.sql").read_text()
    assert "NOT RUN" in sql and "create schema" in sql

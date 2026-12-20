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
    spec = query.validate(["return_ann_1y"], ["asset"], [{"dimension": "asset", "op": "=", "value": "AIR.PA"}])
    assert query.with_default_date(spec, "2026-11-30") == "2026-11-30"
    assert spec.where[-2:] == ["{{ TimeDimension('metric_time', 'day') }} >= '2026-11-01'",
                               "{{ TimeDimension('metric_time', 'day') }} < '2026-12-01'"]
    spec = query.validate(["return_ann_1y"], ["asset", "metric_time__day"], [{"dimension": "asset", "op": "=", "value": "AIR.PA"}])
    assert query.with_default_date(spec, "2026-11-30") is None and len(spec.where) == 1


# ── envelope ────────────────────────────────────────────────────────────────
TODAY = dt.date(2026, 12, 4)
ASSETS = [{"ticker": "TTE.PA", "name": "TOTALENERGIES"}, {"ticker": "AIR.PA", "name": "AIRBUS"},
          {"ticker": "CW8.PA", "name": "AMUNDI MSCI WORLD"}]


class FakeBackend:
    def __init__(self, rows):
        self.rows, self.calls = rows, []

    def recent_metric_dates(self, before):
        return ["2026-12-04", "2026-11-30", "2026-10-30"]  # newest is a partial month

    def asset_names(self):
        return ASSETS

    def query(self, metrics, group_by, where, order_by, limit):
        self.calls.append((metrics, group_by, where, order_by, limit))
        return self.rows


def test_ranking_envelope_has_criterion_parameters_quality_and_disclaimer():
    rows = [{"asset": "A", "sortino_3y": None}, {"asset": "B", "sortino_3y": 2.0}, {"asset": "C", "sortino_3y": 1.0}]
    be = FakeBackend(rows)
    out = query.run(be, ["sortino_3y"], ["asset"], [{"dimension": "asset__sector", "op": "=", "value": "Energy"},
                                                    {"dimension": "asset__pea_eligible", "op": "=", "value": True}],
                    ["-sortino_3y"], 1, today=TODAY)
    assert out["is_ranking"] and out["criterion"] == {"metric": "sortino_3y", "direction": "descending", "then_by": ["asset"]}
    assert out["parameters"]["sortino_3y"] == {"window_years": 3, "risk_free": "estr", "frequency": "monthly", "currency": "EUR"}
    assert rules.SURVIVORSHIP_MESSAGE in out["quality_messages"]
    assert any("1 row(s) without a value" in m for m in out["quality_messages"])
    assert out["disclaimer"] == rules.DISCLAIMER and set(out["disclaimer"]) == {"fr", "en"}
    assert out["rows"] == [{"asset": "B", "sortino_3y": 2.0}]  # null dropped, limit applied after
    assert out["as_of"] == "2026-11-30" and out["universe"] == "asset__sector = Energy AND asset__pea_eligible = True"
    assert be.calls[0][4] == query.FETCH_CAP  # over-fetch so nulls can be dropped


def test_non_ranking_has_no_disclaimer_and_1y_no_survivorship():
    out = query.run(FakeBackend([{"asset": "A", "return_ann_1y": 0.1}]), ["return_ann_1y"], ["asset"], today=TODAY)
    assert not out["is_ranking"] and "disclaimer" not in out
    assert rules.SURVIVORSHIP_MESSAGE not in out["quality_messages"]


def test_grouped_above_asset_says_unweighted_mean():
    out = query.run(FakeBackend([]), ["dividend_yield"], ["asset__sector"], order_by=["-dividend_yield"], today=TODAY)
    assert any("unweighted mean" in m for m in out["quality_messages"])
    assert any("Estimate from Yahoo" in m for m in out["quality_messages"])
    assert out["parameters"]["dividend_yield"]["currency"] is None


# ── smoke-test fixes (2026-12-04) ───────────────────────────────────────────
def test_ranking_without_universe_filter_uses_the_default_universe():
    be = FakeBackend([{"asset": "A", "volatility_ann_3y": 0.1}])
    out = query.run(be, ["volatility_ann_3y"], ["asset"], order_by=["volatility_ann_3y"], today=TODAY)
    where = be.calls[0][2]
    assert "{{ Dimension('asset__pea_eligible') }} = true" in where
    assert "{{ Dimension('asset__asset_type') }} != 'index'" in where
    assert out["universe"].startswith("PEA-eligible stocks and ETFs, indices excluded")


def test_explicit_universe_filter_replaces_the_default():
    be = FakeBackend([])
    out = query.run(be, ["volatility_ann_3y"], ["asset"], [{"dimension": "asset__asset_type", "op": "=", "value": "index"}],
                    today=TODAY)
    assert not any("pea_eligible" in w for w in be.calls[0][2])
    assert out["universe"] == "asset__asset_type = index"


def test_as_of_is_the_latest_complete_month_end():
    assert query.latest_complete_month_end(["2026-12-04", "2026-11-30", "2026-11-20"], TODAY) == "2026-11-30"
    assert query.latest_complete_month_end(["2026-10-30"], dt.date(2026, 11, 1)) == "2026-10-30"
    be = FakeBackend([{"asset": "A", "return_ann_1y": 0.1}])
    out = query.run(be, ["return_ann_1y"], ["asset"], today=TODAY)
    assert out["as_of"] == "2026-11-30"
    assert "{{ TimeDimension('metric_time', 'day') }} >= '2026-11-01'" in be.calls[0][2]
    assert "{{ TimeDimension('metric_time', 'day') }} < '2026-12-01'" in be.calls[0][2]
    assert not any("Partial month" in m for m in out["quality_messages"])


def test_explicit_current_month_date_is_labelled_partial():
    out = query.run(FakeBackend([{"asset": "A", "return_ann_1y": 0.1}]), ["return_ann_1y"], ["asset"],
                    [{"dimension": "metric_time__day", "op": "=", "value": "2026-12-04"}], today=TODAY)
    assert out["as_of"] == "2026-12-04"
    assert any("Partial month" in m and "2026-12-04" in m for m in out["quality_messages"])


def test_name_filter_is_resolved_to_the_ticker():
    be = FakeBackend([{"asset": "TTE.PA", "dividend_yield": 0.05}])
    out = query.run(be, ["dividend_yield"], ["asset"],
                    [{"dimension": "asset__name", "op": "=", "value": "TotalEnergies SE"}], today=TODAY)
    assert out["row_count"] == 1 and "TOTALENERGIES (TTE.PA)" in out["resolved_names"][0]
    assert any("Entity('asset') }} = 'TTE.PA'" in w for w in be.calls[0][2])


def test_unknown_ticker_filter_says_out_of_universe():
    out = query.run(FakeBackend([]), ["pe_ratio"], ["asset"], [{"dimension": "asset", "op": "=", "value": "AAPL"}],
                    today=TODAY)
    assert out["status"] == "unknown_name" and out["row_count"] == 0
    assert "No asset in the universe" in out["message"] and "STOXX 600" in out["message"]


def test_null_values_outside_rankings_carry_a_missing_message():
    rows = [{"asset": "CW8.PA", "return_ann_5y": 0.10}, {"asset": "DCAM.PA", "return_ann_5y": None}]
    out = query.run(FakeBackend(rows), ["return_ann_5y"], ["asset"],
                    [{"dimension": "asset", "op": "in", "value": ["CW8.PA", "DCAM.PA"]}], today=TODAY)
    assert not out["is_ranking"]
    assert any(m.startswith("missing: 1 value(s) of return_ann_5y") and "history shorter than the 5-year window" in m
               for m in out["quality_messages"])


def test_ties_break_on_ticker():
    be = FakeBackend([])
    out = query.run(be, ["expense_ratio"], ["asset"], order_by=["expense_ratio"], today=TODAY)
    assert be.calls[0][3] == ["expense_ratio", "asset"]
    assert out["criterion"]["then_by"] == ["asset"]


def test_date_range_query_shows_the_range():
    rows = [{"asset": "A", "metric_time__day": "2026-01-30", "return_ann_1y": 0.1},
            {"asset": "A", "metric_time__day": "2026-10-30", "return_ann_1y": 0.2}]
    out = query.run(FakeBackend(rows), ["return_ann_1y"], ["asset", "metric_time__day"],
                    [{"dimension": "asset", "op": "=", "value": "AIR.PA"},
                     {"dimension": "metric_time__day", "op": ">=", "value": "2026-01-01"}], today=TODAY)
    assert out["period"] == {"from": "2026-01-01", "to": "2026-10-30"}
    assert out["as_of"] == "2026-01-01 to 2026-10-30"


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


# ── industry dimension ──────────────────────────────────────────────────────
INDUSTRIES = ["Aerospace & Defense", "Banks - Regional", "Specialty Chemicals"]


class IndustryBackend(FakeBackend):
    def industry_values(self):
        return INDUSTRIES


def test_industry_is_a_listed_dimension_next_to_sector():
    dims = {d["name"]: d for d in catalog.list_dimensions()}
    assert dims["asset__industry"]["kind"] == "dimension"
    assert dims["asset__industry"]["operators"] == dims["asset__sector"]["operators"]
    names = list(catalog.DIMENSIONS)
    assert names.index("asset__industry") == names.index("asset__sector") + 1


def test_industry_filter_and_group_by_build_metricflow_refs():
    assert query.build_where({"dimension": "asset__industry", "op": "=", "value": "Aerospace & Defense"}) \
        == "{{ Dimension('asset__industry') }} = 'Aerospace & Defense'"
    spec = query.validate(["sharpe_3y"], ["asset__industry"], [], ["-sharpe_3y"], 5)
    assert spec.group_by == ["asset__industry"]


@pytest.mark.parametrize("typed", ["Aerospace & Defense", "aerospace and defense", "AEROSPACE & DEFENSE",
                                   "Aerospace&Defense", "aerospace-defense"])
def test_industry_key_ignores_case_ampersand_and_punctuation(typed):
    assert query.industry_key(typed) == query.industry_key("Aerospace & Defense")


def test_resolve_industries_maps_onto_stored_spelling():
    filters = [{"dimension": "asset__industry", "op": "in", "value": ["aerospace and defense", "banks regional"]},
               {"dimension": "asset__sector", "op": "=", "value": "Industrials"}]
    out, messages, stop = query.resolve_industries(filters, INDUSTRIES)
    assert stop is None
    assert out[0]["value"] == ["Aerospace & Defense", "Banks - Regional"] and out[0]["op"] == "in"
    assert out[1] == filters[1]
    assert len(messages) == 2


def test_resolve_industries_exact_value_says_nothing():
    out, messages, stop = query.resolve_industries(
        [{"dimension": "asset__industry", "op": "=", "value": "Specialty Chemicals"}], INDUSTRIES)
    assert stop is None and messages == [] and out[0]["value"] == "Specialty Chemicals"


def test_resolve_industries_unknown_returns_close_candidates():
    _, _, stop = query.resolve_industries(
        [{"dimension": "asset__industry", "op": "=", "value": "Aerospace and Defence"}], INDUSTRIES)
    assert stop["status"] == "unknown_industry" and stop["rows"] == []
    assert stop["candidates"] == ["Aerospace & Defense"]
    _, _, stop = query.resolve_industries(
        [{"dimension": "asset__industry", "op": "=", "value": "Shipbuilding"}], INDUSTRIES)
    assert stop["candidates"] == [] and "No industry matched" in stop["message"]


def test_run_with_industry_filter_queries_the_stored_spelling():
    be = IndustryBackend([{"asset": "AIR.PA", "sharpe_3y": 1.2}])
    out = query.run(be, ["sharpe_3y"], ["asset"],
                    [{"dimension": "asset__industry", "op": "=", "value": "aerospace and defense"}],
                    ["-sharpe_3y"], 5, today=TODAY)
    where = be.calls[0][2]
    assert "{{ Dimension('asset__industry') }} = 'Aerospace & Defense'" in where
    assert out["resolved_industries"] and out["resolved_filters"][0]["value"] == "Aerospace & Defense"
    assert any("read as 'Aerospace & Defense'" in m for m in out["quality_messages"])


def test_run_with_unknown_industry_does_not_query():
    be = IndustryBackend([])
    out = query.run(be, ["sharpe_3y"], ["asset"],
                    [{"dimension": "asset__industry", "op": "=", "value": "Shipbuilding"}], ["-sharpe_3y"], 5, today=TODAY)
    assert out["status"] == "unknown_industry" and be.calls == []


def test_month_end_is_found_however_many_dates_the_current_month_has():
    """2026-12-10: three December dates hid 30 November, and values were averaged over all dates."""
    from mcp_server.semantic import Backend

    history = ["2026-12-08", "2026-12-07", "2026-12-04", "2026-11-30", "2026-10-30"]

    class Dated(Backend):
        def __init__(self):
            self.calls = []

        def asset_names(self):
            return [{"ticker": "SAN.PA", "name": "SANOFI"}]

        def query(self, metrics, group_by, where, order_by, limit):
            self.calls.append(where)
            if group_by == ["metric_time__day"]:
                cutoff = [w.split("< '")[1].rstrip("'") for w in where if "< '" in w]
                return [{"metric_time__day": d} for d in history if not cutoff or d < cutoff[0]][:limit]
            return [{"asset": "SAN.PA", "sharpe_3y": 0.4}]

    be = Dated()
    out = query.run(be, ["sharpe_3y"], ["asset"], [{"dimension": "asset", "op": "=", "value": "SAN.PA"}],
                    today=dt.date(2026, 12, 10))
    assert out["as_of"] == "2026-11-30"
    assert any(">= '2026-11-01'" in w for w in be.calls[-1]) and any("< '2026-12-01'" in w for w in be.calls[-1])


def test_no_month_end_is_an_error_never_an_average():
    class Empty(FakeBackend):
        def recent_metric_dates(self, before):
            return []

    be = Empty([{"asset": "A", "return_ann_1y": 0.1}])
    with pytest.raises(query.ValidationError, match="No complete month-end"):
        query.run(be, ["return_ann_1y"], ["asset"], today=TODAY)
    assert be.calls == []


class YearEnd(FakeBackend):
    """December 2025: Frankfurt's last trading day is the 30th, Paris's the 31st."""

    def recent_metric_dates(self, before):
        return ["2025-12-31"]


def test_each_asset_keeps_its_own_month_end():
    be = YearEnd([{"asset": "AIR.PA", "metric_time__day": "2025-12-31T00:00:00", "sharpe_3y": 0.9},
                  {"asset": "SAP.DE", "metric_time__day": "2025-12-30T00:00:00", "sharpe_3y": 0.8}])
    out = query.run(be, ["sharpe_3y"], ["asset"], order_by=["-sharpe_3y"], today=dt.date(2026, 1, 5))
    where = be.calls[0][2]
    assert any(">= '2025-12-01'" in w for w in where) and any("< '2026-01-01'" in w for w in where)
    assert out["rows"] == [{"asset": "AIR.PA", "sharpe_3y": 0.9}, {"asset": "SAP.DE", "sharpe_3y": 0.8}]
    assert out["as_of"] == "2025-12-31"
    assert "Last price of the month earlier than 2025-12-31 for: SAP.DE (2025-12-30)." in out["quality_messages"]


def test_as_of_is_the_date_of_the_assets_returned():
    be = YearEnd([{"asset": "SAP.DE", "metric_time__day": "2025-12-30T00:00:00", "sharpe_3y": 0.8}])
    out = query.run(be, ["sharpe_3y"], ["asset"], today=dt.date(2026, 1, 5))
    assert out["as_of"] == "2025-12-30"
    assert not any("Last price of the month" in m for m in out["quality_messages"])


def test_grouped_above_asset_is_not_split_by_date():
    be = YearEnd([{"asset__sector": "Energy", "sharpe_3y": 0.5}])
    out = query.run(be, ["sharpe_3y"], ["asset__sector"], today=dt.date(2026, 1, 5))
    assert be.calls[0][1] == ["asset__sector"] and out["as_of"] == "2025-12-31"

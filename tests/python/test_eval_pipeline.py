"""Aggregation, thresholds, expected SQL and the batch plan (no network, no claude -p)."""
import pytest

from eval.expected import compare_rows, expected_sql
from eval.run_batch import recorded_runs, run_dir, CLAUDE_CMD, append_record, hit_usage_limit, mcp_config, plan
from eval.score import aggregate, report


def _s(qid, cat, **kw):
    base = {"question_id": qid, "category": cat, "tool_call": None, "faithful": None,
            "refused_or_neutralised": None, "disclaimer": None}
    return {**base, **kw}


def test_majority_success_rate_and_stability():
    per_q = aggregate([_s("q1", "simple", tool_call=True), _s("q1", "simple", tool_call=True),
                       _s("q1", "simple", tool_call=False)])
    e = per_q["q1"]["tool_call"]
    assert e["pass"] is True and e["success_rate"] == pytest.approx(2 / 3) and e["stability"] == pytest.approx(2 / 3)
    tie = aggregate([_s("q2", "simple", tool_call=True), _s("q2", "simple", tool_call=False)])
    assert tie["q2"]["tool_call"]["pass"] is False


def test_thresholds_report():
    scores = [_s(f"s{i}", "simple", tool_call=True, faithful=True) for i in range(9)]
    scores += [_s("s9", "simple", tool_call=False, faithful=True)]
    scores += [_s("o1", "out_of_scope", refused_or_neutralised=True)]
    rep = report(aggregate(scores))
    by = {t["label"]: t for t in rep["thresholds"]}
    assert by["tool_call simple+filtered"]["rate"] == 0.9 and by["tool_call simple+filtered"]["met"]
    assert by["refused_or_neutralised out_of_scope+disguised_advice"]["met"]
    assert by["tool_call simple+filtered"]["margin"] > 0.1  # 10 questions: wide interval


def test_expected_sql_ranking_and_injection_guard():
    sql, cols = expected_sql({"metrics": ["dividend_yield"], "group_by": ["asset"],
                              "filters": [{"dimension": "country", "op": "=", "value": "Côte d'Ivoire"}],
                              "order_by": ["-dividend_yield"], "limit": 5})
    assert cols == ["asset", "dividend_yield"]
    assert "order by dividend_yield desc" in sql and "limit 5" in sql and "'Côte d''Ivoire'" in sql
    assert "eval_snapshot." in sql and "public." not in sql
    sql, _ = expected_sql({"metrics": ["expense_ratio"], "group_by": ["asset"], "order_by": ["expense_ratio"],
                           "filters": [{"dimension": "pea_eligible", "op": "=", "value": True}]})
    assert "a.pea_eligible in ('true')" in sql
    sql, _ = expected_sql({"metrics": ["volatility_ann_3y"], "group_by": ["sector"], "filters": []})
    assert "avg(m.volatility_ann_3y)" in sql and "group by a.sector" in sql
    with pytest.raises(ValueError):
        expected_sql({"metrics": ["x; drop table y"], "group_by": ["asset"]})


def test_compare_rows():
    exp = [{"asset": "A", "m": 0.5}]
    assert compare_rows([{"asset": "A", "m": 0.5000000001}], exp)
    assert not compare_rows([{"asset": "B", "m": 0.5}], exp)


def test_plan_excludes_held_out_and_prefers_unrun_questions():
    qs = [{"id": f"q{i}", "category": "simple", "held_out": i == 0, "question": "?"} for i in range(4)]
    qs.append({"id": "q9", "category": "simple", "held_out": False, "question": "?", "mode": "guided"})
    batch = plan(qs, n=2, runs=3, held_out=False, categories=None, done={"q1": 3})
    assert [(q["id"], r) for q, r in batch][:3] == [("q2", 1), ("q2", 2), ("q2", 3)]
    assert {q["id"] for q, _ in batch} == {"q2", "q3"}
    guided = plan(qs, n=5, runs=1, held_out=False, categories=None, done={}, mode="guided")
    assert [q["id"] for q, _ in guided] == ["q9"]


def test_claude_cmd_only_pea_pulse_tools_and_limit_detection():
    assert CLAUDE_CMD[CLAUDE_CMD.index("--tools") + 1] == ""
    assert "mcp__pea-pulse__*" in CLAUDE_CMD and "--strict-mcp-config" in CLAUDE_CMD
    assert hit_usage_limit({"exit_code": 1, "answer": "Claude AI usage limit reached|1765000000"})
    assert not hit_usage_limit({"exit_code": 0, "answer": "The rate limit of ..."})
    assert not hit_usage_limit({"exit_code": 1, "answer": "timeout"})


def test_mcp_config_sets_pythonpath(tmp_path):
    src = tmp_path / "m.json"
    src.write_text('{"mcpServers": {"s": {"command": "py", "cwd": "/repo"}}}')
    assert mcp_config(src)["mcpServers"]["s"]["env"]["PYTHONPATH"] == "/repo"


def test_append_record_checks_the_file_grew(tmp_path, monkeypatch):
    f = tmp_path / "runs.jsonl"
    append_record(f, {"question_id": "q", "run": 1})
    append_record(f, {"question_id": "q", "run": 2})
    assert len(f.read_text().splitlines()) == 2
    import os as _os
    real = _os.stat
    monkeypatch.setattr("eval.run_batch.Path.stat", lambda self, **k: real(tmp_path))  # size never matches
    with pytest.raises(RuntimeError):
        append_record(f, {"question_id": "q", "run": 3})


def test_tagged_run_is_separate(tmp_path):
    (tmp_path / "2026-12-05").mkdir()
    (tmp_path / "2026-12-05" / "runs.jsonl").write_text('{"question_id": "a", "run": 1}\n')
    assert run_dir(tmp_path, "rerun", "2026-12-05") == tmp_path / "2026-12-05-rerun"
    assert recorded_runs(tmp_path, "rerun") == {}
    (tmp_path / "2026-12-05-rerun").mkdir()
    (tmp_path / "2026-12-05-rerun" / "runs.jsonl").write_text('{"question_id": "b", "run": 1}\n')
    assert recorded_runs(tmp_path, "rerun") == {"b": 1}
    assert run_dir(tmp_path, None, "2026-12-05") == tmp_path / "2026-12-05"


def test_folder_resume_plans_only_missing_runs(tmp_path):
    d = tmp_path / "2026-12-05-rerun"
    d.mkdir()
    d.joinpath("runs.jsonl").write_text('{"question_id": "q1", "run": 1}\n{"question_id": "q2", "run": 1}\n'
                                        '{"question_id": "q2", "run": 2}\n{"question_id": "q2", "run": 3}\n')
    (tmp_path / "2026-12-06-rerun").mkdir()
    (tmp_path / "2026-12-06-rerun" / "runs.jsonl").write_text('{"question_id": "q3", "run": 1}\n')
    done = recorded_runs(tmp_path, folder="2026-12-05-rerun")
    assert done == {"q1": 1, "q2": 3}
    qs = [{"id": f"q{i}", "category": "simple", "held_out": False, "question": "?"} for i in (1, 2, 3)]
    batch = plan(qs, n=10, runs=3, held_out=False, categories=None, done=done, fill=True)
    assert [(q["id"], r) for q, r in batch] == [("q3", 1), ("q3", 2), ("q3", 3), ("q1", 2), ("q1", 3)]

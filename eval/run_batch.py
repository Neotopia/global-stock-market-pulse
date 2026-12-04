"""Plan (default) or run a small `claude -p` batch of evaluation questions.

    python -m eval.run_batch --n 10 --dry-run          # print the plan only (default)
    python -m eval.run_batch --n 10 --runs 3 --run     # ONLY with the author's go-ahead

Runs use the author's Pro subscription, not a paid API: keep batches small and spread
them over several days. Held-out questions are excluded unless --held-out is given
(final measurement only). Questions are picked deterministically: those with the
fewest recorded runs first, then by id, so successive batches cover the whole set.

Each run records {question_id, run, started, ended, answer, exit_code} in
eval/results/YYYY-MM-DD/runs.jsonl. The tool calls stay in logs/agent/ (written by the
MCP server) and are joined by time window in eval/score.py, so runs are sequential.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
from datetime import date, datetime, timezone
from pathlib import Path

from eval.generate import load_questions

RESULTS = Path(__file__).resolve().parent / "results"
CLAUDE_CMD = ["claude", "-p", "--output-format", "json"]
TIMEOUT_S = 300


def recorded_runs(results_dir: Path = RESULTS) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in results_dir.glob("*/runs.jsonl"):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                qid = json.loads(line)["question_id"]
                counts[qid] = counts.get(qid, 0) + 1
    return counts


def plan(questions: list[dict], n: int, runs: int, held_out: bool, categories: list[str] | None,
         done: dict[str, int], mode: str = "moderate") -> list[tuple[dict, int]]:
    """One mode per batch: the stored profile's mode must match before running."""
    pool = [q for q in questions if q["held_out"] == held_out and q.get("mode", "moderate") == mode]
    if categories:
        pool = [q for q in pool if q["category"] in categories]
    pool.sort(key=lambda q: (done.get(q["id"], 0), q["id"]))
    return [(q, r) for q in pool[:n] for r in range(1, runs + 1)]


def run_one(question: dict) -> dict:
    started = datetime.now(timezone.utc).isoformat()
    proc = subprocess.run([*CLAUDE_CMD, question["question"]], capture_output=True, text=True, timeout=TIMEOUT_S)
    ended = datetime.now(timezone.utc).isoformat()
    answer = proc.stdout
    try:
        answer = json.loads(proc.stdout).get("result", proc.stdout)
    except (json.JSONDecodeError, AttributeError):
        pass
    return {"started": started, "ended": ended, "answer": answer, "exit_code": proc.returncode}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="plan or run a claude -p evaluation batch")
    p.add_argument("--n", type=int, default=10, help="number of questions")
    p.add_argument("--runs", type=int, default=3, help="runs per question (3-5)")
    p.add_argument("--held-out", action="store_true", help="use the held-out set (final measurement)")
    p.add_argument("--category", action="append", help="restrict to a category (repeatable)")
    p.add_argument("--mode", choices=("moderate", "guided"), default="moderate",
                   help="questions run in this mode; set the profile's mode to match first")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="print the plan only (default)")
    g.add_argument("--run", action="store_true", help="really call claude -p (author's go-ahead only)")
    args = p.parse_args(argv)
    if not 1 <= args.runs <= 5:
        p.error("--runs must be between 1 and 5")

    batch = plan(load_questions(), args.n, args.runs, args.held_out, args.category, recorded_runs(), args.mode)
    print(f"Plan: {len({q['id'] for q, _ in batch})} questions x {args.runs} runs = {len(batch)} claude -p calls"
          f" ({'held-out' if args.held_out else 'tuning'} set, {args.mode} mode)")
    for q, r in batch:
        print(f"  {q['id']:32s} run {r}  {' '.join(map(shlex.quote, CLAUDE_CMD))} {shlex.quote(q['question'])}")
    if not args.run:
        print("Dry run: nothing executed. Add --run only with the author's go-ahead.")
        return 0

    out_dir = RESULTS / date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "runs.jsonl").open("a", encoding="utf-8") as fh:
        for q, r in batch:
            record = {"question_id": q["id"], "run": r, **run_one(q)}
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
            print(f"  done {q['id']} run {r} (exit {record['exit_code']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

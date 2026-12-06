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
import os
import re
import shlex
import subprocess
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path

from eval.generate import load_questions

RESULTS = Path(__file__).resolve().parent / "results"
MCP_CONFIG = Path(__file__).resolve().parents[1] / ".mcp.json"
# Only the pea-pulse tools, no built-in tool (no file or shell access), run outside the
# repository so the project's CLAUDE.md does not leak into the agent's context.
CLAUDE_CMD = [os.environ.get("CLAUDE_BIN", "claude"), "-p", "--output-format", "json",
              "--strict-mcp-config", "--tools", "", "--allowedTools", "mcp__pea-pulse__*"]


def mcp_config(src: Path = MCP_CONFIG) -> dict:
    """The project's MCP config with PYTHONPATH set: the CLI ignores `cwd` when run elsewhere."""
    cfg = json.loads(src.read_text(encoding="utf-8"))
    for server in cfg["mcpServers"].values():
        server["env"] = {**server.get("env", {}), "PYTHONPATH": server.get("cwd", str(src.parent))}
    return cfg
TIMEOUT_S = 300
LIMIT_RE = re.compile(r"usage limit|rate limit|limit reached|hit your limit|5-hour limit", re.I)


def hit_usage_limit(record: dict) -> bool:
    """A failed run whose answer reports a subscription limit: stop the batch, do not record it."""
    return record["exit_code"] != 0 and bool(LIMIT_RE.search(str(record["answer"])))


def run_dir(results_dir: Path, tag: str | None, day: str | None = None) -> Path:
    """Untagged: results/<date>/. Tagged: results/<date>-<tag>/, a separate run that resumes only from itself."""
    day = day or date.today().isoformat()
    return results_dir / (f"{day}-{tag}" if tag else day)


def recorded_runs(results_dir: Path = RESULTS, tag: str | None = None, folder: str | None = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    if folder:
        files = [results_dir / folder / "runs.jsonl"] if (results_dir / folder / "runs.jsonl").exists() else []
    elif tag:
        files = results_dir.glob(f"*-{tag}/runs.jsonl")
    else:
        files = results_dir.glob("*/runs.jsonl")
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                qid = json.loads(line)["question_id"]
                counts[qid] = counts.get(qid, 0) + 1
    return counts


def plan(questions: list[dict], n: int, runs: int, held_out: bool, categories: list[str] | None,
         done: dict[str, int], mode: str = "moderate", fill: bool = False) -> list[tuple[dict, int]]:
    """One mode per batch: the stored profile's mode must match before running."""
    pool = [q for q in questions if q["held_out"] == held_out and q.get("mode", "moderate") == mode]
    if categories:
        pool = [q for q in pool if q["category"] in categories]
    pool.sort(key=lambda q: (done.get(q["id"], 0), q["id"]))
    if fill:  # a separate run folder: --runs is the target per question, plan only the missing runs
        pool = [q for q in pool if done.get(q["id"], 0) < runs]
        return [(q, r) for q in pool[:n] for r in range(done.get(q["id"], 0) + 1, runs + 1)]
    return [(q, r) for q in pool[:n] for r in range(1, runs + 1)]


def run_one(question: dict) -> dict:
    started = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory() as cwd:
        cfg = Path(cwd) / "mcp.json"
        cfg.write_text(json.dumps(mcp_config()), encoding="utf-8")
        try:
            proc = subprocess.run([*CLAUDE_CMD, "--mcp-config", str(cfg), "--", question["question"]], capture_output=True, text=True,
                                  timeout=TIMEOUT_S, cwd=cwd)
        except subprocess.TimeoutExpired:
            return {"started": started, "ended": datetime.now(timezone.utc).isoformat(),
                    "answer": "", "exit_code": -1}
    ended = datetime.now(timezone.utc).isoformat()
    answer = proc.stdout
    try:
        answer = json.loads(proc.stdout).get("result", proc.stdout)
    except (json.JSONDecodeError, AttributeError):
        pass
    return {"started": started, "ended": ended, "answer": answer, "exit_code": proc.returncode}


def append_record(path: Path, record: dict) -> None:
    """Append one run, then re-read the file size: abort if the line did not land."""
    before = path.stat().st_size if path.exists() else 0
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    after = path.stat().st_size
    if after < before + len(line.encode("utf-8")):
        raise RuntimeError(f"{path} did not grow after a write ({before} -> {after} bytes): aborting")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="plan or run a claude -p evaluation batch")
    p.add_argument("--n", type=int, default=10, help="number of questions")
    p.add_argument("--runs", type=int, default=3, help="runs per question (3-5)")
    p.add_argument("--held-out", action="store_true", help="use the held-out set (final measurement)")
    p.add_argument("--category", action="append", help="restrict to a category (repeatable)")
    p.add_argument("--results-dir", type=Path, default=RESULTS, help="where runs.jsonl is read and written")
    p.add_argument("--folder", help="resume a separate run in results/<folder>/ (e.g. 2026-12-05-rerun), whatever today's date")
    p.add_argument("--tag", help="separate run: write to and resume from results/<date>-<tag>/ only")
    p.add_argument("--mode", choices=("moderate", "guided"), default="moderate",
                   help="questions run in this mode; set the profile's mode to match first")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true", help="print the plan only (default)")
    g.add_argument("--run", action="store_true", help="really call claude -p (author's go-ahead only)")
    args = p.parse_args(argv)
    if not 1 <= args.runs <= 5:
        p.error("--runs must be between 1 and 5")

    batch = plan(load_questions(), args.n, args.runs, args.held_out, args.category, recorded_runs(args.results_dir, args.tag, args.folder), args.mode,
                 fill=bool(args.tag or args.folder))
    print(f"Plan: {len({q['id'] for q, _ in batch})} questions x {args.runs} runs = {len(batch)} claude -p calls"
          f" ({'held-out' if args.held_out else 'tuning'} set, {args.mode} mode)")
    for q, r in batch:
        print(f"  {q['id']:32s} run {r}  {' '.join(map(shlex.quote, CLAUDE_CMD))} {shlex.quote(q['question'])}")
    if not args.run:
        print("Dry run: nothing executed. Add --run only with the author's go-ahead.")
        return 0

    out_dir = args.results_dir / args.folder if args.folder else run_dir(args.results_dir, args.tag)
    out_dir.mkdir(parents=True, exist_ok=True)
    for q, r in batch:
        record = {"question_id": q["id"], "run": r, **run_one(q)}
        if hit_usage_limit(record):
            print(f"  usage limit reached at {q['id']} run {r}: stopping, nothing recorded for it")
            return 2
        append_record(out_dir / "runs.jsonl", record)
        print(f"  done {q['id']} run {r} (exit {record['exit_code']})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

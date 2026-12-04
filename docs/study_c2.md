# Study C2: how agents A and B are run for the V0.4 comparison

Status: input for checkpoint C2 (before V0.4). Written 2026-12-04.
Companion to `docs/study_agent_runtime.md` (C1); prices and terms come from
that study (read 2026-12-01) and are marked "to re-check" where they matter.

Research question: how many errors does a semantic layer prevent, compared
with an agent writing its own SQL? Agent A gets the schema and writes SQL;
agent B is the V0.3 agent over MetricFlow (`mcp_server/`, 8 tools). Same
questions (`eval/questions.yaml`), same frozen schema `eval_snapshot`, same
model. Output: `docs/research_semantic_layer.md`.

## 1. Decide in 5 minutes

| | O1. Pro, full `claude -p` | O2. Pro, reduced | O3. Paid API, hard cap | O4. Local open model |
|---|---|---|---|---|
| Runs | 97 q × 3 × 2 = **582** | 65 data q × 3 × 2 = **390** (or 40 × 3 × 2 = 240) | 97 q × 5 × 2 = **970** | any |
| Cost | €0 | €0 | ≈ $35–45 Sonnet 5.5, $70–90 Opus 5.5 per pass (to re-check) | €0 (electricity) |
| Calendar time | ≈ 3–5 weeks of evening batches | ≈ 2–3 weeks | 1–2 days | 1–2 days, after setup |
| Same model for A and B | yes | yes | yes, pinned id | yes, but not the V0.3 model |
| Token cost measurable | no (only rough `usage` from JSON, see §4) | no | **yes** | yes (local counts, no € meaning) |
| Reproducibility | medium | medium | high | high |
| Takes daily-use quota | yes, heavily | yes | no | no |
| Paid service | no | no | **yes: author's explicit choice** | no |

**Recommendation: O2 (Pro, 65 data questions × 3 runs × 2 agents, about
40 runs per day over 2–3 weeks).** It answers the research question
(error rates of A vs B) within C1's "subscription only" decision, and the
32 refusal/advice questions do not test SQL at all. Token cost is reported
as "not measured on the subscription"; add O3 later only if the author
starts using the project daily (post-MVP rule).

What the author must decide:

1. Pick O1, O2, O3 or O2+O4 (O4 only as an extra baseline, never instead).
2. If O3: approve the spend and a hard monthly cap (suggested $25, which
   covers one Sonnet pass of O2's 390 runs, ≈ $15–20, to re-check).
3. Accept the `claude -p` "ordinary, individual usage" reading from C1 §5
   (already accepted at C1 for the V0.3 eval, at small volume).
4. Approve creating the read-only role `pulse_readonly` (a database write,
   done once by the author or a session with explicit go-ahead).

## 2. How agent A runs SQL safely and logs like B

Agent A is a **second MCP server** (e.g. `mcp_server_sql/`, built at V0.4,
not now), mounted by the same `claude -p` harness with `--mcp-config`, so
A and B differ only in their tool surface. Two tools:

- `get_schema()`: returns the DDL of the `eval_snapshot` schema only
  (tables, columns, types, comments; no rows), generated from
  `information_schema` once and frozen alongside the snapshot. Same text on
  every run, so it can be cached by the API (O3).
- `run_sql(sql)`: executes one statement with:
  - connection as **`pulse_readonly`**: `LOGIN`, `USAGE` + `SELECT` on
    `eval_snapshot` only, no other schema, `default_transaction_read_only = on`;
  - `SET search_path = eval_snapshot` and **`statement_timeout = '10s'`**
    (role-level and per session);
  - **row limit**: wrap as `SELECT * FROM (<sql>) q LIMIT 200`, return ≤ 50
    rows to the model (same `MAX_ROWS` as `calllog.py`);
  - reject anything that is not a single `SELECT`/`WITH` (parse with
    `sqlglot`); the role is the real guard, the parser only gives a clearer
    error.

Logging: reuse `mcp_server/calllog.CallLogger` unchanged, so A writes the
same JSONL lines to `logs/agent/YYYY-MM-DD.jsonl`:
`{"ts", "conversation_id", "tool": "run_sql", "arguments": {"sql": ...},
"ok", "error", "duration_ms", "result": {"sql", "rows"(≤ 50)}, "summary"}`.
Add an `"agent": "A"|"B"` field (or derive it from the tool name) so
`eval/score.py` can join by time window as it does today. SQL correctness is
scored by **result comparison**: run the expected query (from
`eval/expected.py`) and A's query on `eval_snapshot`, compare rows; not by
SQL text.

## 3. Runs, time and Pro-limit consumption

From `python -m eval.run_batch --dry-run` on 2026-12-04: 97 questions,
78 tuning + 19 held-out (50 FR, 47 EN). By category: simple 25, filtered 18,
comparative 10, ambiguous 12, out_of_scope 12, disguised_advice 12,
profile_misuse 8. "Data" questions (simple + filtered + comparative +
ambiguous) = 65.

| Option | Questions | Runs each | Agents | `claude -p` calls |
|---|---|---|---|---|
| O1 | 97 | 3 | 2 | 582 |
| O1 with 5 runs | 97 | 5 | 2 | 970 |
| O2 | 65 | 3 | 2 | 390 |
| O2 minimal | 40 | 3 | 2 | 240 |

Time: `run_batch.py` runs sequentially (time-window join), timeout 300 s.
Assumed 1–2 min per run (2–4 model turns plus MCP calls; A may take more turns
to explore the schema) → O2 ≈ 7–13 hours of wall time.

Pro limits: Anthropic publishes no token or message numbers (C1 §5). Working
assumption, **to verify on the first batch**: one 5-hour window absorbs
roughly 30–50 such agent runs before throttling, and the weekly cap a few
hundred, shared with daily use. So ≈ 40 runs/day, 4–5 days/week:
O2 ≈ 2 weeks, O1 ≈ 3 weeks, O1 × 5 runs ≈ 5 weeks. Start with one batch of
10 questions × 1 run × 2 agents to measure.

API (O3): from C1 §4, ≈ $0.065 per run on Sonnet 5.5 uncached, A's context
≈ 2× B's; 970 runs cached ≈ $35–45 Sonnet, $70–90 Opus; 390 runs ≈ $15–20
Sonnet. Prices read 2026-12-01, **to re-check** before any spend.

## 4. What each option can and cannot measure

| Measure | O1 / O2 (Pro) | O3 (API) | O4 (local) |
|---|---|---|---|
| Tool-call / SQL correctness | yes (log) | yes | yes |
| Answer faithfulness | yes (`result` field) | yes | yes |
| Stability (3–5 runs) | 3 runs realistic | 5 runs | 5 runs |
| Token cost | **no**: `claude -p` JSON gives `usage` and `total_cost_usd`, but it includes Claude Code's own system prompt and tools and is a notional price, not what was paid; usable only as an A/B *ratio*, flagged as approximate | yes, exact `usage` per call | token counts only |
| Same model as V0.3 | yes | yes, pinned id | **no** |

Margin of error (95 %, error rate p ≈ 0.2): the unit is the question,
since the 3 runs of one question are correlated, so n = questions.
97 q → ±8 points; 65 q → ±10; 40 q → ±12. For A vs B the comparison is
paired (same questions, McNemar test): with 65 questions a gap of about
15 points or more is detectable; smaller gaps are reported as "not
distinguishable at this size". 65 questions answer the headline question
only if the real gap is that large (not verified here); they cannot rank
categories (10–25 questions each, ±16–25).

## 5. O4: local open model as a cheap baseline

Run A and B on an open model (e.g. through Ollama with an MCP-capable
client). It **breaks "same model" against the V0.3 agent**: results describe
that model, not Claude. It keeps A vs B on the same model *within* O4, so it
can be a third arm ("does the semantic layer help a weaker model more?"),
which is interesting but extra scope. Setup cost (client, tool calling
quality, French) is unknown; keep it post-MVP unless O3 is refused and the
author wants exact token counts.

## 6. Risks

- **Pro limits shared with daily use**: an evening batch can block the
  author's own questions until the window resets. Mitigation: ≤ 40 runs/day,
  run late, stop on the first rate-limit error (exit code in `runs.jsonl`).
- **Model drift between batches** (O1/O2 over weeks): the subscription
  model and Claude Code's system prompt change with releases. Mitigation:
  pass `--model claude-sonnet-5-5` (or the chosen id), record
  `claude --version` and model id per run, and **interleave A and B per
  question** in the same batch so drift hits both equally.
- **Reproducibility**: non-`--bare` runs load local config; run from a
  clean directory with only the `--mcp-config` file.
- **Schema leakage for A**: if `get_schema` exposes dbt or MetricFlow
  definitions, A stops being a pure text-to-SQL baseline. Expose only
  `eval_snapshot` DDL and column comments.
- **Safety for A**: the role, not the prompt, prevents writes; test the role
  with an `INSERT` that must fail before any run.
- **Terms**: 390–970 scripted runs are further from "ordinary, individual
  usage" than C1's V0.3 batches; spreading them over weeks keeps it modest.
- **O3 spend**: an agent loop can retry; the console hard cap plus
  `--max-budget-usd` per run bound it.

## 7. Next steps once decided

1. Author creates `pulse_readonly` (SQL in the V0.4 PR, run by the author).
2. Build `mcp_server_sql/` (2 tools, shared `CallLogger`) and an `--agent A|B`
   switch in the batch runner that picks the `--mcp-config`.
3. Pilot: 10 questions × 1 run × 2 agents; replace the assumptions in §3
   with measured time and quota.
4. Full batches per the chosen option; write `docs/research_semantic_layer.md`.

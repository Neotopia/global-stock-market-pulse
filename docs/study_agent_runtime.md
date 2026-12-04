# Study: where the agent and its evaluation run

Status: input for checkpoint C1 (before V0.3), with a note for C2 (before V0.4).
Written 2026-12-01. Prices and terms were read on that date; re-check them at C1.

## 1. The decision

V0.3 exposes the natural-language agent as a local MCP server (`mcp_server/`,
8 tools). The current decision (2026-11-26) is: no paid Claude API, the agent
runs from Claude Desktop / Claude Code on the author's subscription. C1 must
confirm or change that, for two different jobs:

- **daily use**: the author asks questions about PEA-eligible stocks and ETFs;
- **evaluation**: 80–100 questions in `eval/questions.yaml`, each run 3–5
  times against the frozen `eval_snapshot` schema, 20 % held out, scored on
  tool-call correctness and answer faithfulness (both by script), with exit
  thresholds ≥ 90 % tool-call on simple/filtered, ≥ 80 % overall, ≥ 95 %
  faithfulness, 100 % refusal/neutralisation on out-of-scope and disguised
  advice.

C2 adds a research comparison: agent A (text-to-SQL) against agent B
(MetricFlow / MCP), which needs automated, repeatable runs of both.

## 2. Options

1. **MCP + Claude Desktop / Claude Code, by hand, on the subscription.** The
   author types each question. The client owns the system prompt; our rules
   live in server instructions, tool descriptions, the MCP prompt and the tool
   results.
2. **Paid Claude API via the Python SDK.** A script owns the loop, the system
   prompt, the model, the tool list. Per-token billing, an API key, a spending
   cap.
3. **Scripted Claude Code headless (`claude -p`) on the subscription**, with
   `--mcp-config` pointing at our MCP server and `--output-format json`.
4. **Manual evaluation on a reduced sample** (e.g. 40 questions × 1 run), free.

## 3. Comparison

| Criterion | 1. Desktop/Code by hand | 2. Paid API (SDK) | 3. `claude -p` on subscription | 4. Reduced manual sample |
|---|---|---|---|---|
| Cost | €0 beyond subscription | ≈ $15–70 for one full eval pass (see §4); C2 ≈ 2–3× | €0 beyond subscription, but eats the 5-hour and weekly limits shared with daily use | €0 |
| Automation | None | Full (loop, retries, batch) | Full at the shell level (loop over questions, parse JSON) | None |
| Reproducibility | Low: client version, client system prompt, model choice and memory can change silently | High: model id pinned, prompt versioned, temperature not tunable on current models but everything else fixed | Medium: model pinnable (`--model`), `--bare` skips local config, but Claude Code's own system prompt changes with each release | Low, and small n |
| System-prompt control | None (append only via MCP instructions/prompt) | Total | Partial: `--append-system-prompt` or full replace with `--system-prompt` | None |
| Guardrail strength | Rules only in MCP surface + tool results; the client prompt sits above them | Strongest: rules in our own system prompt **and** in the tool results | Middle: our appended or replacing prompt + tool results | Same as 1 |
| Setup effort | Already planned (MCP server) | SDK loop, key, cap, cost logging: ~1–2 days | Shell/Python wrapper around `claude -p`: ~0.5 day | Spreadsheet + checklist |
| Privacy | Consumer plan: questions and tool results go to Anthropic under the consumer terms and the account's training setting | Commercial terms: API inputs not used for training by default | Consumer plan, same as 1 | Same as 1 |
| Terms of use | Intended use | Intended use | **Grey zone**, see §5 | Intended use |
| Repeated runs (3–5×) | Tedious: 300–500 manual questions | Trivial | Easy, limited by usage caps | Usually 1 run only |

Data sent in every option is market data and the author's own profile
(`get_user_profile`); no third-party personal data. The privacy difference
therefore matters mainly for the profile.

## 4. Cost estimate for the paid API (option 2)

Source: <https://platform.claude.com/docs/en/about-claude/pricing>, read
2026-12-01. Current model ids and prices per million tokens (input / output):

| Model | Id | Input | Output | Cache hit | Batch (−50 %) |
|---|---|---|---|---|---|
| Claude Opus 5.5 | `claude-opus-5-5` | $4 | $20 | $0.20 | $2 / $10 |
| Claude Sonnet 5.5 | `claude-sonnet-5-5` | $2 | $10 | $0.10 | $1 / $5 |
| Claude Haiku 5.5 | `claude-haiku-5-5` | $0.10 | $0.50 | $0.01 | $0.05 / $0.25 |

There is no free tier; minimum credit purchase is $5. The same page notes that
some Max/Ultra/Team plans include monthly API credits
(<https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers>,
not read in detail).

Assumptions per question run (agent B): system prompt + 8 tool schemas
≈ 4 000 tokens, 2–4 tool calls so ≈ 4 model turns, cumulative input
≈ 25 000 tokens, output ≈ 1 500 tokens (answer + tool arguments + thinking).

| Scenario | Runs | Sonnet 5.5 | Opus 5.5 |
|---|---|---|---|
| One run, no caching | 1 | ≈ $0.065 | ≈ $0.13 |
| Full eval: 100 q × 5 runs, no caching | 500 | ≈ $33 | ≈ $65 |
| Same with prompt caching (most input is a repeated prefix) | 500 | ≈ $12–15 | ≈ $25–30 |
| Small eval: 100 q × 3 runs, cached | 300 | ≈ $8 | ≈ $16 |
| C2: A + B, 100 q × 5 runs each, cached (A's schema context assumed ≈ 2× B's) | 1 000 | ≈ $35–45 | ≈ $70–90 |

Each eval pass is repeated as the prompt or tools change; budget 3–5 passes
before V0.3 exits, so roughly **$40–75 on Sonnet 5.5, $80–150 on Opus 5.5**,
and about the same again for C2. A console spending cap (e.g. $25/month) bounds
the risk. Faithfulness is scored by script, so no LLM-judge cost is added.
These numbers are estimates; a first run of 10 questions would replace them
with measured `usage` figures.

## 5. Scripted `claude -p` on the subscription: what the sources say

- Headless mode exists and fits the job: `claude -p`, `--mcp-config`,
  `--output-format json` (includes `total_cost_usd` and usage),
  `--append-system-prompt` / `--system-prompt`, `--allowedTools`, `--bare`,
  `--model`, `--max-budget-usd`.
  Source: <https://code.claude.com/docs/en/headless>, read 2026-12-01.
- **`--bare` does not use the subscription login**: it needs
  `ANTHROPIC_API_KEY`. So the reproducible, config-free mode is the API path;
  on the subscription the run must be non-bare, which loads local `CLAUDE.md`,
  hooks, skills and memory unless they are kept out (e.g. run from a clean
  directory). Same source.
- Pro, Max and Ultra plans use Consumer Terms. "Advertised usage limits for
  Pro, Max, and Ultra plans assume ordinary, individual usage of Claude Code
  and the Agent SDK." OAuth is "designed to support ordinary use of Claude
  Code"; developers building products, including with the Agent SDK, "should
  use API key authentication". The restriction targets third parties routing
  users through subscription credentials, not one person scripting their own
  CLI, but "ordinary, individual usage" is not defined.
  Source: <https://code.claude.com/docs/en/legal-and-compliance>, read
  2026-12-01.
- Consumer Terms (effective 2025-10-08), section 3: forbids accessing the
  services "through automated or non-human means", "except when you are
  accessing our Services via an Anthropic API Key" or where Anthropic permits
  it. Claude Code is not named there; its own docs document `-p` for scripts
  and CI, which reads as a permitted automated use, but the terms do not say
  so explicitly. Source: <https://www.anthropic.com/legal/consumer-terms>,
  read 2026-12-01.
- Usage limits: Pro and Max have a 5-hour session limit and a weekly limit,
  shared between claude.ai, Claude Desktop and Claude Code. Exact token or
  message numbers are not published. Source:
  <https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan>,
  read 2026-12-01.

Reading: a few hundred scripted runs of the author's own MCP agent, by the
author, for the author, is close to "ordinary, individual usage", but it is
batch evaluation, it relies on an interpretation, and it can exhaust the
weekly limit needed for daily use. Treat it as acceptable at small volume, not
as a foundation for C2.

## 6. Scoring tool-call correctness from `logs/agent/`

The MCP server logs every tool call locally (git-ignored). That log is the
scoring source in every option, because the scorer must not depend on the
client's transcript format. For it to be scorable:

- each record carries a **run id** and a **question id**, so calls can be
  grouped per question and per repetition. Options 2 and 3 set them from the
  harness (environment variable or an extra argument read by the server);
  in options 1 and 4 the author must start each question with a marker
  (e.g. a `run_id` passed through a tiny `start_eval_run` convention or a
  timestamp window recorded in a sheet) — the weakest link of manual runs;
- each record has timestamp, tool name, arguments (as JSON), result status,
  and the quality messages and disclaimer returned;
- the expected calls per question live in `eval/questions.yaml`; the scorer
  compares the ordered/unordered set of (tool, key arguments) to the log.

Faithfulness needs the final answer text, which the server never sees:
option 2 has it in the response, option 3 in the `result` field of the JSON
output, options 1 and 4 need copy-paste into a file.

## 7. Hybrids

- **H1: option 1 for daily use + option 4 for C1 evaluation.** Free and inside
  the terms, but 40 questions at 80 % gives a 95 % margin of error of about
  ±12 points (1.96 × √(0.8 × 0.2 / 40) ≈ 0.124); 100 questions × 1 run gives
  about ±8. The thresholds (90 %, 95 %, 100 %) cannot be distinguished from
  80–85 % at that size, and the 3–5 repetitions disappear.
- **H2: option 1 for daily use + option 3 for evaluation.** Free, automated,
  repeatable within usage caps; relies on the "ordinary use" reading and on a
  non-bare run; the client prompt is Claude Code's (coding-oriented), not the
  Desktop one users see.
- **H3: option 1 for daily use + option 2 for evaluation only.** Daily use
  stays free; evaluation gets a pinned model, our own system prompt (identical
  to the rules shipped in the MCP surface), full automation and clean terms,
  for an estimated $40–75 (Sonnet 5.5) before V0.3. The SDK harness can mount
  the same MCP tools, so what is evaluated is the same server.

Caveat for H3 (and H2): the evaluation does not test the exact Desktop client
experience. Mitigation: re-run the 20 % held-out set by hand in Desktop once,
as a smoke test.

## 8. What C2 needs

Agent A and agent B must run the same questions, same model, same number of
repetitions, under the same harness, with logs in one format. Only option 2
gives that cleanly: a text-to-SQL agent is not an MCP-only client experience,
and comparing two agents under a client prompt neither of them controls would
measure the client. Option 3 could host both (A as a second MCP server), but
doubles the volume against the subscription limits and keeps the terms
question open. At C2, plan for the API (≈ $70–150 depending on model and
passes) or narrow the comparison.

Update 2026-12-04: C1 chose subscription only; the C2 options and
recommendation are in `docs/study_c2.md`.

## 9. Recommendation

**Default for C1 (accept or reject):** keep option 1 (MCP + Claude Desktop /
Claude Code on the subscription) for daily use, and run the V0.3 evaluation
with option 2 (paid API, `claude-sonnet-5-5`, prompt caching, monthly cap
$25), built so the same harness serves C2; use option 3 only for quick local
smoke runs of a handful of questions.

**Note for C2:** plan the A-vs-B comparison on the API from the start; budget
roughly $70–150 and pin one model id for both agents.

If the paid API stays excluded, the fallback is H2 (`claude -p` on the
subscription, ≤ 100 q × 3 runs, spread over several days), with the terms
reading in §5 accepted explicitly; H1 cannot test the exit thresholds.

## 10. Open questions for the author

1. Is a spend of about $40–75 before V0.3 (and $70–150 at C2) acceptable, and
   under what monthly cap?
2. Does the plan include monthly API credits (Max/Ultra/Team) that would cover
   this?
3. Which subscription (Pro, Max, Ultra)? It sets how many scripted runs fit in
   a week.
4. Is the author comfortable relying on the "ordinary, individual usage"
   reading for scripted `claude -p` runs, or prefer to ask Anthropic support?
5. Is the account's "help improve Claude" (training) setting on or off? It
   decides how the profile data in options 1, 3 and 4 is treated.
6. Should the evaluated system prompt be the API harness's own prompt, or
   should the evaluation deliberately reproduce the Desktop experience?
7. Sonnet 5.5 or Opus 5.5 as the evaluated model (the daily client model is
   chosen in the app, so they may differ)?

## Sources (all read 2026-12-01)

- Claude API pricing: <https://platform.claude.com/docs/en/about-claude/pricing>
- Claude Code headless / `claude -p`: <https://code.claude.com/docs/en/headless>
- Claude Code legal and compliance: <https://code.claude.com/docs/en/legal-and-compliance>
- Anthropic Consumer Terms (effective 2025-10-08): <https://www.anthropic.com/legal/consumer-terms>
- Claude Code with Pro or Max plan:
  <https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan>

Not verified: exact subscription usage limits (not published), whether API
credits come with the author's plan, real token counts per question (estimates
in §4), and the privacy/training setting of the author's account.

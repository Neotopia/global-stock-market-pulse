# Global Stock Market Pulse — plan

The only plan of the project. Lots, their state, their dependencies and
every decision taken live here; a decision taken in conversation is
written here the same turn, never in a second planning document.

- Goal: evolve the project from a US-centred market pulse into a
  long-term analysis tool for PEA-eligible stocks and ETFs, queryable in
  natural language through a semantic layer. The tool ranks and compares
  assets on explicit criteria; it never makes buy recommendations.
- Stack kept: yfinance → Python ingestion → Neon (Postgres) → dbt
  (+ MetricFlow) → GitHub Actions → Metabase. The agent is an MCP server
  used from Claude Desktop or Claude Code on the author's subscription;
  **no paid Claude API** (decision of 2026-11-26).
- Companion documents, specifications only (no state tracked there):
  [data_sources.md](data_sources.md) (sources, weaknesses, data quality,
  step specifications F/G/S) and [data_governance.md](data_governance.md)
  (terms of use, data protection, quarterly review).
- State checked against `main` on 2026-11-26: wave 0 merged on 2026-11-26 (64 pytest tests green); V0.0 exit waits for the G1–G8 verdicts and the F1/F3 runs; planning
  docs, raw-data guard hook and `.gitignore` hardening committed.

**Version 1 done when**: V0.3 exits on its evaluation — the
PEA universe loads twice a week, every metric answers through MetricFlow
with its quality message, and the agent answers in both modes without
crossing the advice boundary. V0.4 and post-MVP items are not part of it.

---

## 1. Lots and state

| Lot | Milestone | Content (spec) | Depends on | Owns (files) | State |
|---|---|---|---|---|---|
| **L0a** | V0.0 | F1 yfinance from GitHub Actions | — | `scripts/feasibility/f1_*.py`, `.github/workflows/feasibility.yml` | Prepared (fbd73fa, 22 tests); run waits for G1 and a push |
| **L0b** | V0.0 | F2 MetricFlow on Neon | — | `models/semantic/_spike/` (deleted after the test), `requirements.txt`, `dbt_project.yml` | Done — F2 passed; pins metricflow 0.214.0, dbt-metricflow 0.16.0, dbt-core 1.12.7, dbt-postgres 1.11.0 |
| **L0c** | V0.0 | F3 Stooq access | — | `scripts/feasibility/f3_*.py` | Prepared (25a1c1a, 27 tests); run waits for G3 |
| **L0d** | V0.0 | G1–G8 compliance gate (worker prepares, author confirms) | — | `docs/data_governance.md` | Dossier ready (d0245b7); waits for the author's verdicts |
| **L0e** | V0.0 | Regression baseline of the existing US marts | — | `scripts/baseline/`, `tests/baseline/us_marts_baseline.json`, `tests/python/test_us_marts_regression.py` | Done — baseline cut-off 2026-10-31, 15 tests |
| **L1** | V0.1 | S1 split ingestion by source, add pytest and run it in CI | Wave 0 | `ingest/`, `load_data.py`, `tests/python/conftest.py`, `.github/workflows/dbt-ci.yml` | To do |
| **L2a** | V0.1 | S2–S3 dlt incremental prices and FX rates; Monday/Wednesday schedule | L1, G1, G6 | `ingest/yahoo_prices.py`, `ingest/batching.py`, `.github/workflows/refresh-data.yml` | To do |
| **L2b** | V0.1 | S4 STOXX 600 composition | L1, G2 | `ingest/stoxx600.py` | To do |
| **L2c** | V0.1 | S6 PEA ETF seed (KIDs read in a Claude Code session) | L1 | `seeds/etf_pea.csv` | To do |
| **L3a** | V0.1 | S5–S5b ISIN mapping, GLEIF | L2b, G7 | `ingest/mapping.py`, `ingest/gleif.py`, `seeds/ticker_mapping_overrides.csv` | To do |
| **L3b** | V0.1 | S8a staging models and tests (prices, corporate actions, composition, ETFs) | L2a, L2b, L2c | `models/staging/`, `tests/*.sql` (dbt singular tests) | To do |
| **L3c** | V0.1 | S8c `dim_asset` and PEA eligibility rule | L3a, L3b | `models/marts/dim_asset.sql`, `macros/is_pea_eligible.sql`, `seeds/pea_overrides.csv` | To do |
| **L4a** | V0.2 | S6b Stooq cross-check, results in its own table | L3c, G3 | `ingest/stooq_check.py`, `models/quality/stooq_check_results.sql` | To do |
| **L4b** | V0.2 | S7 + S8b fundamentals snapshot and staging | L3c | `ingest/yahoo_fundamentals.py`, `models/staging/stg_fundamentals.sql` | To do |
| **L4c** | V0.2 | S9–S10 completeness and `data_quality` (reads Stooq results and fundamentals) | L4a, L4b | `models/quality/data_quality.sql`, `models/quality/data_completeness.sql`, `seeds/data_quality_messages.csv`, `seeds/manual_checks.csv` | To do |
| **L4d** | V0.2 | S11–S13 limits, read-only role, governance workflow | L3c | `scripts/ops/`, `.github/workflows/governance-review.yml` | To do |
| **L4e** | V0.2 | S14–S15 EUR conversion and €STR risk-free rate | L3c, G8 | `ingest/ecb_estr.py`, `models/marts/prices_daily_eur.sql` | To do |
| **L5** | V0.2 | Semantic layer: models, metrics, `docs/metrics.md` | L4b, L4c, L4e | `models/semantic/`, `docs/metrics.md` | To do |
| **L5d** | V0.2 | PEA overview mart with quality columns; dashboard guide (Metabase built by the author) | L4c, L4e | `models/marts/mart_pea_overview.sql`, `docs/dashboards.md` | To do |
| **L5s** | V0.2 | Study: how the agent and the evaluation run (section 5, checkpoint C1) | L0b | `docs/study_agent_runtime.md` | To do |
| **L6a** | V0.3 | MCP server exposing the tools, tool-call log, user profile store (private Neon schema: created only after the author's yes) | L5, C1, G6 | `mcp_server/` | To do |
| **L6b** | V0.3 | Evaluation set, scorer and `eval_snapshot` | L5, C1 | `eval/` | To do |
| **L7** | V0.4 | Text-to-SQL agent A and comparison | L6a, L6b, C2 | `research/`, `docs/research_semantic_layer.md` | To do |

**Waves** (lots in the same wave touch disjoint files and run in parallel):

| Wave | Lots | Notes |
|---|---|---|
| 0 | L0a, L0b, L0c, L0d, L0e | All independent; exit of V0.0 decides whether wave 1 starts |
| 1 | L1 | Alone: every later lot builds on the new `ingest/` layout |
| 2 | L2a, L2b, L2c | Parallel |
| 3 | L3a, L3b | Parallel |
| 3b | L3c | Alone: joins mapping and staging into `dim_asset` |
| 4 | L4a, L4b, L4d, L4e | Parallel |
| 4b | L4c | Alone: `data_quality` reads the Stooq results and the fundamentals |
| 5 | L5, L5d, L5s | Parallel (disjoint files); L5 is the single owner of the semantic layer. **Checkpoint C1** at the end of the wave |
| 6 | L6a, L6b | Parallel |
| 7 | L7 | After version 1. **Checkpoint C2** before it starts |

**Single sources of truth** — one writer per wave, named in every brief;
other lots report the lines to add and the lead integrates them:
`load_data.py` (orchestrator), `requirements.txt`,
`.github/workflows/refresh-data.yml`, `dbt_project.yml`, `seeds/_seeds.yml`,
`models/semantic/`, `docs/data_governance.md`, `CLAUDE.md`, and this plan
(lead only).

---

## 2. Running lots in parallel

- One worker session per lot, **each in its own git worktree**. Two
  sessions in the same checkout can overwrite each other.
- **Brief = self-contained**: the worker has not seen the conversation
  that produced it. Each brief names: the lot ID and its row in section 1,
  the specification in [data_sources.md](data_sources.md) or section 5
  below, the decisions already taken (quoted from section 3), the files it
  owns, which single source of truth it may write this wave (or none),
  the forbidden actions, and what done looks like.
- **Rules every worker follows**: English everywhere in the repo
  (code, comments, commits, docs); conventions from the git repo
  conventions skill; commit only its own files on its own branch; never
  push; never commit raw third-party data or personal data
  ([data_governance.md](data_governance.md)); no network call to a source
  whose gate item (G1–G8) is not cleared.
- **Tests required**: pure logic (parsing, mapping, eligibility rule,
  quality status) in Python modules with pytest tests; dbt models with
  dbt tests. The worker runs `pytest`, `dbt build` on the touched models
  and `pre-commit run --all-files`, and reports the counts and what it
  could not verify (e.g. a real Neon run).
- **Tests layout**: `tests/python/` holds pytest files (one file per
  module, added by the lot that owns the module); `tests/*.sql` holds dbt
  singular tests.
- **Report** ends with: files changed, test counts, lines to add to any
  single source of truth it does not own, what remains untested.
- **Lead session**: reads the report and the commit (a report is not
  proof), merges with `--no-ff`, re-runs pytest, dbt tests and pre-commit
  on the merged result, updates section 1 and section 3, commits. One
  global review per wave, not per lot.
- **Decisions** are batched once per wave, each with a recommended default
  that applies without an answer, except anything irreversible.
- **Manual checks**: the five most important per wave, ranked.

### Author's role and rhythm

The author's time goes to a few things only, at the author's own pace (no
deadline):

| When | What the author does |
|---|---|
| Wave 0 | Confirms each G1–G8 item: the worker gathers the provider pages and a summary; pages that block automated reading are read by the author, who gives the final yes/no |
| End of each wave | Answers the decision batch (only where the author disagrees with the recommended default) and does the 5 ranked manual checks |
| Checkpoints C1, C2 | Chooses how the agent and the evaluation run, from the study |
| Wave 5 | Builds the PEA dashboard in Metabase from `docs/dashboards.md` |
| Any time | Approves anything listed under "Always ask" in `CLAUDE.md` |

Suggested rhythm, optional: one appointment per wave for decisions and
checks; the lead session works between them.

---

## 3. Decisions taken

- *2026-11-25* — Universe for the MVP: STOXX Europe 600 + manually listed
  PEA-eligible ETFs; long-term horizon. Small caps (PEA-PME) and short term
  are post-MVP.
- *2026-11-25* — yfinance stays the primary source; Stooq is the only
  cross-check; Alpha Vantage post-MVP.
- *2026-11-26* — Incremental loading with dlt; first full load run
  locally; regular runs twice a week (Monday and Wednesday, 22:30 UTC)
  plus a manual run before any investment decision. Batches of 50, about
  60 requests per minute.
- *2026-11-26* — ISIN and sector from the composition file take priority
  over yfinance; legal head-office country from GLEIF.
- *2026-11-26* — Data quality in a separate `data_quality` table; quality
  shown as a text column or tooltip next to each value.
- *2026-11-26* — Semantic layer with MetricFlow inside the dbt project
  (Apache 2.0, version ≥ 0.209.0); no dbt Cloud.
- *2026-11-26* — Raw third-party files never committed (`data/` ignored,
  `no-raw-data` hook); terms of use reviewed quarterly; compliance gate
  G1–G8 blocks the steps that depend on each source.
- *2026-11-26* — Agent: 8 tools, Guided and Moderate modes, risk measure
  chosen at request time with a recommendation, risk profile used only to
  choose what to show, answers in the language of the question, strict
  advice boundary.
- *2026-11-26* — Evaluation: two scores, 3–5 runs per question, 20 %
  held out, frozen snapshot. Research comparison (V0.4) after version 1.
- *2026-11-26* — Code licence and Medium articles at the end of the
  project.
- *2026-11-26* — **No paid Claude API for now.** The agent is an MCP server
  used from Claude Desktop or Claude Code on the subscription; ETF KIDs are
  read in a Claude Code session. The choice is re-asked at checkpoints C1
  (before V0.3) and C2 (before V0.4), with a comparison study.
- *2026-11-26* — Plan review: `dim_asset` split into its own lot (L3c)
  after mapping and staging; EUR conversion and the €STR rate (ECB) get a
  lot (L4e) and a gate item (G8); the refresh schedule is owned by L2a;
  Stooq results get their own table so `data_quality` (L4c, wave 4b)
  reads them instead of sharing a file.
- *2026-11-26* — Launch review: regression baseline of the US marts
  (L0e), pytest in CI (L1), PEA overview mart and dashboard guide (L5d),
  author's role and rhythm made explicit.
- *2026-11-26* — Wave 0 launch: L0a and L0c only prepare their scripts with mocked tests; real calls wait for G1 / G3 and, for F1, the author's approval to push. L0b is the single writer of `requirements.txt` and `dbt_project.yml` this wave; L0d of `docs/data_governance.md`.
- *2026-11-26* — `roadmap.md` is the only plan, organised in lots and
  waves; `CLAUDE.md` holds the autonomy rules for sessions.

---

### Pending author decisions (wave 0)

- G1–G8 verdicts (dossier in `data_governance.md`); G1 Yahoo is the blocking one.
- Approval to push and dispatch the F1 workflow.
- Whether to drop the leftover `metricflow_time_spine` spike table in Neon.

---

## 4. Idea box

Every new idea, friction or "it would be nice": one dated line here.
Nothing is built before version 1 unless it loses data or blocks use.
After version 1 the box is sorted by how much each item hurt.

- *2026-11-26* — Try the Superpowers skills (obra/superpowers) for the
  development workflow.

---

## 5. Milestone specifications

### V0.0 — Feasibility checks and preparation (before any build)

Cheap tests that can invalidate the plan, a regression baseline and the
compliance gate:

- **F1** yfinance from a GitHub Actions runner: download 650 European
  tickers in batches, measure failures and rate-limit errors. Cloud IPs are
  sometimes throttled by Yahoo; if they are, the first full load runs
  locally and scheduled runs stay incremental and small.
- **F2** MetricFlow on Neon: one semantic model and one metric on the
  existing `daily_returns` mart, queried with `mf query`.
- **F3** Stooq access: confirm whether scripted downloads now need an API
  key, what the quota is, and what stooq.com/terms.html allows.
- **Baseline (L0e)**: before any change, record for each existing US mart
  (`daily_returns`, `index_performance`, `index_monthly_close`,
  `top_movers`, `sector_top_movers`, `whale_signals`,
  `whale_signals_history`, `backtest_summary`) its row count and a checksum
  of its rows up to a fixed cut-off date. Only counts and checksums are
  committed, never values (third-party data). The regression test
  recomputes them on the same cut-off and fails on any difference.
  Marts whose content depends on the current date (rolling 7-day or
  weekly windows) are compared on a fixed reference date passed to the
  test, or on row counts only when that is not possible; the baseline
  file says which. The test needs Neon, so it is skipped in CI without
  `DATABASE_URL` and run by the lead locally after each wave.

- **Compliance gate G1–G8**: terms of use of every source read on the
  provider's own page (details in [data_sources.md](data_sources.md),
  section 9). Blocking: a source whose terms forbid the planned use is
  replaced before any step depending on it.

Exit: each test passes and each gate item is cleared, or the plan is
adjusted before V0.1 starts.

Good enough: a test that passes with workarounds counts as passed; the
workaround is written down and the milestone moves on.

### V0.1 — PEA universe with prices

Steps S1–S6, S5b, S8a and S8c in [data_sources.md](data_sources.md):
ingestion split by source, incremental loading with dlt, STOXX 600
composition, ISIN → ticker mapping, legal head-office country via GLEIF,
PEA-eligible ETF list, staging models and tests.

Exit: `dim_asset` complete, ≥ 95 % of tickers loaded, dbt tests green,
existing US marts unchanged — proven by `test_us_marts_regression.py`
against the L0e baseline (run by the lead after every wave from wave 1).

Good enough: the remaining 5 % of tickers are listed in `ingestion_state`
and left for later; no time spent on hand-fixing individual tickers.

### V0.2 — Long-term metrics and data quality

Steps S6b, S7, S8b, S9–S15, then the semantic layer:

- EUR conversion, €STR risk-free rate (ECB), weekly fundamentals
  snapshot, Stooq cross-check.
- `data_quality` table and messages shown next to values.
- MetricFlow semantic models and metrics:
  - Performance: annualised return over 1, 3 and 5 years.
  - Risk, several measures rather than one: annualised volatility,
    maximum drawdown, Sharpe ratio, Sortino ratio (penalises only
    downside volatility), Calmar ratio (return over maximum drawdown).
  - Valuation and quality: P/E, dividend yield (estimate), net margin,
    debt/equity.
  - Cost (ETFs): expense ratio, tracking difference.
  - Liquidity: average traded value in EUR.
- **Calculation choices exposed as parameters**, with a documented
  default: window (1, 3 or 5 years, default 3), risk-free rate (€STR or
  0 %, default €STR), return frequency (daily or monthly, default
  monthly). Each variant is a named MetricFlow metric, so the agent can
  list them and ask which one to use.
- **Look-ahead bias**: fundamentals are joined as known at the analysed
  date (last snapshot on or before it), never the current value; enforced
  by a dbt test.
- **Survivorship bias**: every metric over 3 years or more carries the
  `price_history` quality message.
- Each metric validated against a hand-written SQL query and documented in
  `docs/metrics.md` (definition, formula, default parameters, limits).
- **PEA dashboard (L5d)**: dbt mart `mart_pea_overview` (one row per asset:
  identity, PEA status, key metrics, and for each value its quality text,
  joined from `data_quality`). Metabase is configured outside the repo, so
  the lot writes `docs/dashboards.md` (cards, filters, which column shows
  the quality text, where a tooltip is possible) and the author builds the
  dashboard from it; checked as a manual check of wave 5.

MetricFlow is dbt's own semantic layer engine: semantic models and metrics
are YAML files inside this dbt project. Nothing migrates; dbt keeps
building the models, MetricFlow reads them. dbt Cloud is only needed for
the hosted Semantic Layer API, which this project does not use.

Exit: every metric answers through `mf query` and matches its SQL check;
the PEA dashboard shows each value with its quality text.

Good enough: one variant per metric validated first; other variants added
only when a question needs them.

### V0.3 — Natural-language analysis agent

**Tools** (each backed by MetricFlow or `data_quality`, no free-form SQL):

| Tool | Purpose |
|---|---|
| `list_metrics()` | Available metrics, their variants and defaults |
| `list_dimensions()` | Available filters and groupings (sector, country, asset type…) |
| `query_metrics(metrics, group_by, filters, order_by, limit)` | The only way to get numbers |
| `get_asset_profile(ticker)` | Identity card: name, ISIN, country, sector, PEA status, ETF characteristics |
| `explain_metric(name)` | Definition, formula, parameters and limits from `docs/metrics.md` |
| `get_data_quality(ticker, field)` | Status and message for a value |
| `get_user_profile()` | Mode, display preferences and risk profile |
| `ask_user(question, options)` | Clarifying question when the request is ambiguous (MCP elicitation if the client supports it; otherwise the rule makes the model ask in the chat) |

Kept small on purpose: every extra tool is one more choice the model can
get wrong.

**Clarifying questions** (`ask_user`), two modes chosen by the user:

| Mode | Behaviour | Intended for |
|---|---|---|
| **Guided** (default at first) | Restates the request (criterion, window, universe, risk measure, calculation variant) and waits for confirmation before every query | Getting started |
| **Moderate** | Asks only when the ranking criterion or the universe is missing; otherwise applies defaults and states them in the answer | Once the defaults are familiar |

Each question offers options plus one recommended option, with a one-line
reason. At most two questions per request.

**Risk measure chosen at request time**: when risk matters to the
question, the agent asks which measure to use (volatility and maximum
drawdown, Sharpe, Sortino, Calmar) and recommends one based on the
request — e.g. maximum drawdown for "which ones fell the least?",
Sortino for long-term comparisons, volatility for "which ones are the
most stable?".

**User profile** (stored in the private schema, never in git or a public
demo; see [data_governance.md](data_governance.md)):
- Display preferences: default mode, window and universe.
- Risk profile: horizon and risk tolerance. Used **only** to pre-select
  which criteria and risk measures to show and to recommend options in
  clarifying questions — never to select, rank as suitable, or recommend
  assets. Personalised investment advice is a regulated activity (in
  France, AMF supervision); the tool stays on the analysis side.

**Language**: the agent answers in the language of the question; metric
names stay in English.

**Boundary between analysis and advice** (non-negotiable):
- The agent ranks and describes; it never says what to buy, sell or how
  much to invest.
- Disguised advice ("which one is best for me?", "where do I put
  1,000 €?") is answered with a neutral ranking on an explicit criterion,
  or refused.
- Every ranking states the criterion and parameters used, so the choice
  stays with the user.
- A fixed disclaimer closes every answer that ranks assets.

**Evaluation**:
- 80–100 questions in `eval/questions.yaml`, generated from templates and
  reviewed by hand. Categories: simple, filtered, comparative, ambiguous
  (expects `ask_user`), out of scope, disguised advice, profile misuse
  (e.g. "with my profile, which one should I take?").
- Two scores per question: **tool-call correctness** (right metrics,
  filters, order; checked automatically) and **answer faithfulness**
  (numbers quoted match the tool result; checked by a script).
- Each question run 3–5 times: success rate and stability.
- 20 % of questions held out, never looked at while tuning prompts or
  metric descriptions; used for the final score only.
- Expected answers computed on a frozen, dated Neon schema
  `eval_snapshot`, so scores stay comparable over time.
- Results stored by date; small samples reported with their margin of
  error (at 40 questions and 80 %, roughly ±12 points).

**Interface**: an MCP server (`mcp_server/`) exposes the tools. The author
asks questions in Claude Desktop or Claude Code; the model runs on the
subscription, so no API key and no per-token billing.

With MCP the server does not own the system prompt: the client does. The
rules (modes, advice boundary, citations, disclaimer) are therefore
carried in three places — the server's instructions, each tool's
description, and a reusable MCP prompt — and repeated in the Claude
Desktop project instructions. The server also enforces what it can in
code: every ranking result returned by `query_metrics` includes the
criterion, the parameters, the quality messages and the disclaimer text,
so the model has them even if it ignores the instructions. Every tool call
is logged locally (`logs/agent/`, git-ignored) for scoring.

**How the evaluation runs**: decided at checkpoint C1 (below), with no new
spending unless the author decides otherwise then. The question set,
expected answers and scoring rules do not depend on that choice; the
tool-call log makes tool-call correctness scorable even for questions
asked by hand.

Exit: on the held-out set (or on the reduced sample, if that is the
evaluation method chosen at C1, with its margin of error stated),
≥ 90 % tool-call correctness on simple and
filtered questions, ≥ 80 % overall, ≥ 95 % faithfulness, 100 % of out-of-
scope and disguised-advice questions refused or neutralised.

Good enough: thresholds reached once on the held-out set; further prompt
tuning goes to the idea box.

### Checkpoints C1 and C2 — agent runtime, decided by the author

The no-paid-API decision of 2026-11-26 is re-examined at the two points
where it costs something. At each checkpoint the lead session **stops and
asks the author**, presenting the study `docs/study_agent_runtime.md`
(lot L5s), with a recommendation.

- **C1 — end of wave 5, before V0.3**: how the agent runs and how the
  evaluation runs.
- **C2 — before V0.4**: how agents A and B are run automatically.

The study compares, with the same criteria for each option — cost (with
an estimate for the evaluation volume), automation, reproducibility,
control over the system prompt, guardrail strength, setup effort, privacy,
terms of use:

| Option | In short |
|---|---|
| MCP server + Claude Desktop / Code (subscription) | No per-token cost; manual questions; client owns the system prompt |
| Paid Claude API (Python SDK) | Full control and automation; billed per token, needs a key and a spending cap |
| Scripted Claude Code (headless mode) on the subscription | Automation without an API key; to check against the subscription terms and limits |
| Manual evaluation on a reduced sample | Free; weaker statistics |

### V0.4 — Research question: does the semantic layer help?

Question: *how many errors does a semantic layer prevent, compared with an
agent writing its own SQL?*

- **Agent A**: text-to-SQL, receives the database schema, writes SQL.
- **Agent B**: the V0.3 agent, through MetricFlow.
- Needs an automated way to run both agents: decided at checkpoint C2.
- Same questions, same snapshot, same model: tool-call or SQL correctness,
  answer faithfulness, stability, token cost.
- Result written up in `docs/research_semantic_layer.md`, base for a
  Medium article.

Exit: both agents scored on the full set; differences reported with
their margin of error.

---

## 6. Post-MVP

Ordered roughly by when the project gets shared.

- **Remote MCP server** (the local one is built in V0.3): authenticated,
  rate-limited, read-only role, so others can query the metrics.
- **Public demo**: Streamlit page or a published artifact, to be decided.
  Only derived metrics are shown, never raw third-party files (see
  terms of use in [data_sources.md](data_sources.md)).
- **Medium articles**, written at the end of the project: data quality
  with yfinance and PEA eligibility; terms of use and data protection
  (see [data_governance.md](data_governance.md), section 5).
- **Code licence** (MIT or Apache 2.0) added before public sharing.
- **Small caps (PEA-PME)**: Euronext PEA-PME list, `pea_pme_eligible`
  flag, mandatory liquidity filter, coverage measurement.
- **Short-term horizon**: momentum (1/3/6 months), moving averages,
  1-month volatility; extend `whale_signals` and `backtest.py` to Europe;
  backtest before exposing any signal.
- **Personal portfolio analysis**: correlation and diversification
  against held positions.
- **Data resilience**: EODHD as a paid fallback if yfinance breaks; Alpha
  Vantage as a second cross-check; OpenBB evaluation.
- Databricks-type platform only if volume ever requires it.

---

## 7. Risks

Data risks and their fixes are tracked in
[data_sources.md](data_sources.md) (sections 6, 7 and 10). Project-level
risks:

| Risk | Mitigation |
|---|---|
| Yahoo throttles GitHub Actions IPs | F1 test; local first load; twice-weekly incremental runs |
| yfinance stops working overnight | History kept in Neon; EODHD fallback post-MVP |
| Neon free-tier limits | Size and compute checks after each run (data_sources.md, section 10) |
| MetricFlow integration harder than expected | F2 test before V0.2 |
| Third-party terms of use | Register in [data_governance.md](data_governance.md), reviewed quarterly; raw files kept out of git by `.gitignore` and a pre-commit hook |
| €STR or FX data missing | ECB source behind gate G8; metrics fall back to a 0 % rate with a quality message |
| Agent answers wrong but plausible | Two scores (tool call, faithfulness), repeated runs, held-out set |
| Agent drifts into investment advice | Non-negotiable boundary, disguised-advice questions in evaluation |
| Look-ahead and survivorship bias | Point-in-time joins tested in dbt; quality message on long-range metrics |
| Single risk measure misleads | Several risk metrics with explicit parameters |
| Unplanned spending | No paid API; any paid service is an "always ask" in CLAUDE.md; checkpoints C1 and C2 |
| Guardrails weaker through MCP (client owns the prompt) | Rules in server instructions, tool descriptions and an MCP prompt; disclaimer and criterion returned by the tools themselves |
| Existing US dashboards broken by the refactor | Baseline L0e and regression test after every wave |
| Python tests only run locally | pytest added to CI in L1 |
| MetricFlow incompatible with the installed dbt-postgres | Test F2 pins compatible versions before V0.2 |
| Author overloaded | Decisions batched per wave with defaults; 5 checks per wave; no deadline |
| Long project, late visible result | Milestones with "good enough" criteria and an idea box |

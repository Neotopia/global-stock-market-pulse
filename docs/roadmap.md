# Roadmap — PEA universe, semantic layer and analysis agent

Goal: evolve the project from a US-centred market pulse into a long-term
analysis tool for PEA-eligible stocks and ETFs, queryable in natural
language through a semantic layer. The tool ranks and compares assets on
explicit criteria; it does not make buy recommendations.

Stack kept: yfinance → Python ingestion → Neon (Postgres) → dbt (+ MetricFlow)
→ GitHub Actions → Metabase.

This file holds the milestones and their order. Step details (S0–S10),
sources, weaknesses and data quality rules live in
[data_sources.md](data_sources.md); this file does not repeat them.

---

## Milestones

### V0.0 — Feasibility checks (before any build)

Three cheap tests that can invalidate the plan:

- **F1** yfinance from a GitHub Actions runner: download 650 European
  tickers in batches, measure failures and rate-limit errors. Cloud IPs are
  sometimes throttled by Yahoo; if they are, the first full load runs
  locally and scheduled runs stay incremental and small.
- **F2** MetricFlow on Neon: one semantic model and one metric on the
  existing `daily_returns` mart, queried with `mf query`.
- **F3** Stooq access: confirm whether scripted downloads now need an API
  key, what the quota is, and what stooq.com/terms.html allows.

- **Compliance gate G1–G7**: terms of use of every source read on the
  provider's own page (details in [data_sources.md](data_sources.md),
  section 9). Blocking: a source whose terms forbid the planned use is
  replaced before any step depending on it.

Exit: each test passes and each gate item is cleared, or the plan is
adjusted before V0.1 starts.

### V0.1 — PEA universe with prices

Steps S1–S6 and S8 (prices part) in [data_sources.md](data_sources.md):
ingestion split by source, incremental loading with dlt, STOXX 600
composition, ISIN → ticker mapping, legal head-office country via GLEIF,
PEA-eligible ETF list, staging models and tests.

Exit: `dim_asset` complete, ≥ 95 % of tickers loaded, dbt tests green,
existing US marts unchanged.

### V0.2 — Long-term metrics and data quality

Steps S6b, S7, S8 (fundamentals part), S9, S10, then the semantic layer:

- EUR conversion, weekly fundamentals snapshot, Stooq cross-check.
- `data_quality` table and messages shown next to values.
- MetricFlow semantic models and metrics: annualised return 1/3/5 years,
  annualised volatility, max drawdown, Sharpe ratio, P/E, dividend yield
  (estimate), net margin, debt/equity, ETF expense ratio and tracking
  difference, average traded value in EUR.
- Each metric validated against a hand-written SQL query and documented in
  `docs/metrics.md`.

MetricFlow is dbt's own semantic layer engine: semantic models and metrics
are YAML files inside this dbt project. Nothing migrates; dbt keeps
building the models, MetricFlow reads them. dbt Cloud is only needed for
the hosted Semantic Layer API, which this project does not use.

Exit: every metric answers through `mf query` and matches its SQL check.

### V0.3 — Natural-language analysis agent

- Agent tools: `list_metrics()`, `list_dimensions()`,
  `query_metrics(metrics, group_by, filters, order_by, limit)`, backed by
  MetricFlow — no free-form SQL.
- Claude API tool-use loop; system prompt requires citing metrics, filters
  and the data quality message of every value used, and refusing
  out-of-scope questions (e.g. "what should I buy?").
- Evaluation set `eval/questions.yaml`: 40 questions (simple, filtered,
  comparative, ambiguous, out of scope) with the expected answer or tool
  call; evaluation script and score history.
- Interface: CLI.

Exit: ≥ 90 % on simple and filtered questions, ≥ 80 % overall, 100 % of
out-of-scope questions refused.

---

## Post-MVP

Ordered roughly by when the project gets shared.

- **Expose the semantic layer as an MCP server**, so any MCP client
  (Claude Desktop, Claude Code) can query the metrics.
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

## Risks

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
| Agent answers wrong but plausible | Evaluation set, mandatory citations |
| Long project, late visible result | Three milestones, each one usable on its own |

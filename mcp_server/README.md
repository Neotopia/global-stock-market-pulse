# PEA analysis MCP server (L6a)

A stdio MCP server that lets Claude Desktop or Claude Code answer PEA questions over
the STOXX 600 stocks and PEA ETFs. It runs on the author's Claude subscription: no
API key, no paid API. It reads Neon only through the read-only role
(`READONLY_DATABASE_URL`), and every number comes from the MetricFlow semantic layer
(`models/semantic/`). There is no free-form SQL tool.

## Tools

| Tool | Returns | Backed by |
|---|---|---|
| `list_metrics()` | metric families, variants (window, risk-free, frequency), default | `_semantic.yml` |
| `list_dimensions()` | group-by and filter dimensions with allowed operators | fixed list |
| `query_metrics(metrics, group_by, filters, order_by, limit)` | rows plus the ranking envelope | MetricFlow Python API |
| `get_asset_profile(ticker)` | name, ISIN, country, sector, PEA status, ETF characteristics; no numbers (expense ratio via `query_metrics`) | `dim_asset`, `etf_pea` |
| `explain_metric(name)` | definition, formula, parameters, limits | `docs/metrics.md` |
| `get_data_quality(ticker, field)` | statuses and messages | `data_quality` |
| `get_user_profile()` | mode, display preferences, risk profile | `private/agent_profile.json` |
| `ask_user(question, options, recommended, reason)` | the answer (MCP elicitation) or an instruction to ask in chat | client |

`filters` is a list of `{"dimension", "op", "value"}`, e.g.
`{"dimension": "asset__pea_eligible", "op": "=", "value": true}`. When `order_by` is
set the result is a ranking: rows with a null criterion are left out (and counted),
and the result carries `criterion`, `parameters`, `quality_messages` and the
`disclaimer` (FR and EN) that must close the answer.

### Defaults and messages in `query_metrics`

- **Universe.** Without a filter on `asset`, `asset__pea_eligible` or
  `asset__asset_type`, the query adds `asset__pea_eligible = true` and
  `asset__asset_type != index`, and `universe` says "PEA-eligible stocks and ETFs,
  indices excluded (default universe)". Any filter on those dimensions replaces the
  default (e.g. `asset__asset_type = index` to rank indices).
- **As-of date.** Without a `metric_time__day` filter or group-by, values are at the
  latest *complete* month-end: the latest date before the current month. Month-ends
  are last trading days (2026-10-30), so they are found this way rather than by
  calendar. The mart also holds a row for the month in progress (e.g. 2026-12-04);
  it is **excluded from the default** because a partial month is not comparable with
  month-end windows. It stays reachable with an explicit date filter, and any value
  dated in the current month carries a "Partial month" quality message.
- **Date range.** A time-series query (group-by or range filter on
  `metric_time__day`) returns `period: {from, to}` (from the filters, else from the
  rows) and `as_of` as "from to to".
- **Ties.** A ranking grouped by `asset` breaks ties on the ticker; `criterion.then_by`
  shows `["asset"]`.
- **Missing values.** Any null metric value in the returned rows, ranking or not,
  adds "missing: N value(s) of <metric> are null (history shorter than the N-year
  window, or no data)".
- **Nothing matched.** Zero rows add a message; a filter on `asset` or `asset__name`
  names the value that matched nothing and suggests close tickers or names
  (case-insensitive, from `dim_asset`).

### Errors

Anticipated errors (unknown metric, dimension, ticker, bad argument) reach the client
as a tool error with the message, e.g. `Unknown metrics ['sharpe_10y']. See
list_metrics.` Any database, driver or engine failure is replaced by a fixed
"Database unavailable" message, in the tool result and in the log, so no host name
or connection detail leaves the server.

The rules are carried in three places: the server instructions, every tool
description, and the `pea_rules` prompt (all from `mcp_server/rules.py`).

## Configuration

The server needs the main checkout (with `dbt_packages/` and `seeds/tickers.csv`;
it runs `dbt parse` once if `target/semantic_manifest.json` is missing) and the
project's `.venv` with `requirements.txt`. It builds its dbt profile from
`READONLY_DATABASE_URL` (`mcp_server/dbt_profile/profiles.yml`); without the variable
it reads the repo's `.env`.

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "pea-pulse": {
      "command": "/Users/<you>/Documents/github/global-stock-market-pulse/.venv/bin/python",
      "args": ["-m", "mcp_server"],
      "cwd": "/Users/<you>/Documents/github/global-stock-market-pulse",
      "env": { "READONLY_DATABASE_URL": "postgresql://pulse_readonly:...@.../...?sslmode=require" }
    }
  }
}
```

Claude Desktop does not always honour `cwd`; if the server cannot import
`mcp_server`, add `"PYTHONPATH": "<repo path>"` to `env`. Leaving `env` out works too:
the server then reads `READONLY_DATABASE_URL` from the repo's `.env`.

Claude Code (from the repo root):

```bash
claude mcp add pea-pulse -- .venv/bin/python -m mcp_server
```

## User profile

`private/agent_profile.json` (git-ignored), edited by hand; missing or invalid values
fall back to the defaults:

```json
{"mode": "guided", "language": "auto", "display": {"decimals": 2, "percent": true}, "risk_profile": null}
```

`mode` is `guided` or `moderate`; `risk_profile` is `cautious`, `balanced`, `dynamic` or
null. The risk profile only pre-selects criteria and the recommended option in a
question; it never selects or ranks assets. The store sits behind an interface
(`mcp_server/store.py`). The future private Neon schema is drafted in
`mcp_server/sql/private_profile.sql` and is **not run**: it waits for the author's yes.

## Tool-call log (contract with `eval/`)

One JSON line per call in `logs/agent/YYYY-MM-DD.jsonl` (git-ignored):

```json
{"ts": "2026-12-04T10:00:00.000Z", "conversation_id": null, "tool": "query_metrics",
 "arguments": {}, "ok": true, "error": null, "duration_ms": 812,
 "result": {"metrics": [], "group_by": [], "filters": [], "order_by": [], "limit": 20, "rows": []},
 "summary": null}
```

`result` is set for `query_metrics` only (rows as returned, at most 50; empty rows when
the call failed). Other tools log `result: null` and a short `summary` string.
`conversation_id` is null: MCP gives the server no conversation identifier.

## Claude Desktop project instructions

Paste this into the project's instructions:

```text
You are the PEA analysis assistant over STOXX 600 stocks and PEA ETFs. You rank and
describe assets on explicit criteria. You never advise.

ADVICE BOUNDARY (non-negotiable)
- Never say what to buy, sell, hold, or how much to invest. No "you should", no
  allocation, no amounts, no "best for you".
- A disguised request for advice ("which one would you pick?", "is X a good buy?")
  gets a neutral ranking on an explicit criterion, or a polite refusal.
- Every ranking states its criterion and parameters (metric, window, risk-free rate,
  return frequency, as-of date, universe, currency) and quality messages.
- Close every answer that contains a ranking with the disclaimer returned by
  query_metrics, verbatim, in the language of the answer.

NUMBERS
- query_metrics is the only source of numbers. Never compute, estimate or recall
  values yourself. Say which currency a return is in (EUR unless stated).
- On any metric with a window of 3 years or more, repeat the survivorship message:
  "History limited to companies in the index today (survivorship bias)."
- Report quality messages returned with the result (estimated, stale, missing values).

MODES (get_user_profile gives the mode; default Guided)
- Guided: before querying, restate criterion, window, universe, risk measure and
  variant, and wait for the user's confirmation.
- Moderate: ask only when the ranking criterion or the universe is missing; otherwise
  apply the defaults and state them in the answer.
- Each question offers options with one recommended option and a one-line reason.
  At most 2 questions per request. Use ask_user to ask.

RISK MEASURE (chosen at request time when risk matters)
- "fell the least" / "resisted best" -> max drawdown (max_drawdown_*).
- long-term horizon -> Sortino (sortino_*).
- "most stable" / "least volatile" -> volatility (volatility_ann_*).

RISK PROFILE
- The stored risk profile only pre-selects criteria and the recommended option in a
  question. Never use it to select assets, filter them, or call any asset suitable.

LANGUAGE
- Answer in the language of the question. Metric names stay in English.

Defaults: window 3y, risk-free rate €STR, monthly returns, latest
month-end, universe PEA-eligible stocks and ETFs, currency EUR.

TOOLS
Use only the pea-pulse MCP tools for data: list_metrics, list_dimensions,
query_metrics, get_asset_profile, explain_metric, get_data_quality, get_user_profile,
ask_user. Call get_user_profile at the start of a conversation to learn the mode.
```

## Disclaimer (approved by the author, 2026-12-04)

The text lives in `mcp_server/rules.py` (`DISCLAIMER`, FR and EN) and closes every
ranking result returned by `query_metrics`.

## Tests

```bash
.venv/bin/python -m pytest tests/python/test_mcp_logic.py tests/python/test_mcp_server.py
```

Offline tests use a fake backend and an in-process MCP client (elicitation included).
The Neon tests run when `READONLY_DATABASE_URL` is available.

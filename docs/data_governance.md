# Data governance — terms of use and data protection

Living document. Records, for every source and tool, what its terms allow,
what the project stores, and what may become public. Reviewed **every
quarter** (with the STOXX 600 composition refresh) and **before any public
sharing** (demo, MCP server, article).

Last review: 2026-11-26. Public repository checked the same day: `.envrc`
contains only `dotenv`; no secret found in the git history (the README
connection string is a placeholder, recorded as a known false positive in
`.secrets.baseline`). Findings marked "secondary" come from third-party
descriptions, not from the provider's own text, and must be confirmed on
the provider's page at the next review.

---

## 1. Register of sources and tools

| Source / tool | Licence or terms found | Confidence | Stored where | May be public |
|---|---|---|---|---|
| **yfinance** (library) | Apache 2.0; README states Yahoo's API is for personal use only and that data rights follow Yahoo's terms | Primary (project README) | — | Code: yes |
| **Yahoo Finance** (data) | Yahoo terms restrict redistribution; personal use | Secondary | Neon | Derived metrics only |
| **GLEIF** | LEI data under CC0 1.0, free access, API and daily ISIN → LEI CSV | Primary | Neon (+ `data/` cache) | Yes |
| **iShares / BlackRock holdings file** | Data may not be reproduced or redisseminated without prior written permission | Primary (fund pages) | Neon (+ `data/` cache) | No raw file; derived metrics only |
| **SSGA / SPDR holdings files** | Copyright protected; European terms prohibit reproduction or distribution without permission; US terms not found | Primary (regional pages) | Neon and `seeds/tickers.csv` (in git) | **Open decision** (section 4) |
| **Finviz** (via `finvizfinance`) | Terms reportedly prohibit automated scraping (terms page not read) | Secondary | Neon (`ticker_news_raw`) | No; **open decision** (section 4) |
| **Wikipedia** (S&P 500 fallback) | CC BY-SA, attribution required | Primary (general) | Neon | Yes, with attribution |
| **Stooq** | Described as free for non-commercial use; API key now reported for scripted downloads; low daily quota; data may fall under exchange terms | Secondary | Neon (cross-check only) | No; derived checks only |
| **ECB Data Portal** (€STR) | Reuse of ECB statistics allowed with source quoted (to confirm, gate G8) | Secondary | Neon | Derived metrics, source quoted |
| **FinanceDatabase** | MIT licence | Primary (package metadata) | Neon (+ `data/` cache) | Yes, keeping the licence notice |
| **dlt** | Open source (licence to confirm in S2) | To check | — | Code: yes |
| **MetricFlow** | Apache 2.0 from version 0.209.0 (October 2025); earlier versions BSL or AGPL | Primary (dbt Labs) | — | Code: yes; pin ≥ 0.209.0 |
| **Claude (subscription)** via Claude Desktop / Claude Code and the MCP server | Consumer subscription terms; no paid API used (decision of 2026-11-26) | To check | KID facts in `seeds/etf_pea.csv` | Extracted facts: yes |
| **Neon** | Free tier, provider terms | — | Hosts all data | No (private database) |
| **Alpha Vantage, EODHD, OpenBB** | Post-MVP | Not checked | — | — |

---

## 2. Data protection rules

### 2.1 What never enters git

| Item | Protection |
|---|---|
| Secrets (`DATABASE_URL`, API keys) | `.env`, `profiles.yml`, `.dlt/secrets.toml` ignored; `detect-secrets` hook; GitHub secrets in CI |
| Raw third-party files (holdings files, downloads, caches) | `data/` ignored; `no-raw-data` hook blocks `data/`, `private/`, spreadsheets, columnar files and anything over 500 KB, even if force-added |
| Personal data (portfolio, positions) | `private/` ignored; never sent to a public demo |
| Agent and evaluation logs | `eval/runs/` and `logs/agent/` ignored |

A file committed by mistake stays in git history after deletion. Report
it at once; history is only rewritten with explicit approval.

### 2.2 Database access

- One **read-only Neon role** for everything that only reads (Metabase,
  agent, MCP server, demo). The write role is used only by the ingestion
  workflow.
- Personal portfolio data, when added, lives in a separate schema with no
  grant to the read-only role used by public-facing tools.
- The agent's user profile (mode, preferences, horizon, risk tolerance)
  lives in the same private schema. It is personal data: never committed,
  never shown in a demo, passed to Claude (through the MCP server) only as
  the few fields the agent needs to choose which criteria to show.

### 2.3 CI logs

The repository is public, so GitHub Actions logs are public. Workflows
never print raw rows, connection strings or values derived from secrets
(GitHub masks secrets, not values built from them).

### 2.4 Claude (Desktop, Code and MCP server)

Only public documents (ETF KIDs), metric results and the profile fields
listed above reach Claude. No personal portfolio data is passed without a
deliberate decision recorded here. No API key exists for this project;
creating one is an "always ask" in `CLAUDE.md`.

---

## 3. Public sharing checklist

Run before publishing a demo, an MCP server, screenshots or an article:

- [ ] Only derived metrics shown, no raw third-party file or price table.
- [ ] Screenshots checked: no personal data, no raw third-party tables.
- [ ] Sources credited (GLEIF, Wikipedia, FinanceDatabase, Yahoo Finance).
- [ ] Read-only role used; MCP server authenticated and rate-limited if remote.
- [ ] Section 1 reviewed within the last quarter.
- [ ] `LICENSE` file present for the code, stating it does not cover
  third-party data.

---

## 4. Open decisions

| Decision | Options | Recommendation |
|---|---|---|
| `seeds/tickers.csv` publishes SPDR top holdings in a public repo | Keep (only tickers, names, sectors: low risk); or move to Neon only | Read SSGA US terms; until then low risk, decide at next review |
| Finviz scraping for volatile tickers, analyst picks and news | Keep for the US dashboards; or replace (e.g. volatility computed from yfinance prices) | Read finviz.com terms; replace if scraping is prohibited |
| Code licence | MIT or Apache 2.0 | Add before public sharing (post-MVP) |

---

## 5. Quarterly review

- A scheduled GitHub Actions workflow (`governance-review.yml`, first day
  of January, April, July and October) opens an issue "Quarterly data
  governance review" with the checklist below. It needs no secret beyond
  the default `GITHUB_TOKEN`.
- The review is done by hand (or with Claude in a working session), not by
  the analysis agent: the agent of milestone V0.3 only reads metrics.
- Checklist:
  - [ ] Re-read the terms of every source in section 1; update
    "Last review" and the confidence column.
  - [ ] Run `pre-commit run --all-files` and scan git history for
    secrets and raw data files.
  - [ ] Check the repository on GitHub for files that should not be public.
  - [ ] Re-check open decisions (section 4).
  - [ ] Close the issue with a one-line summary of what changed.

## 6. Article idea

A Medium article on terms of use and data protection in a personal
finance data project (what each source allows, how raw data is kept out of
a public repo). Written at the end of the project, post-MVP.

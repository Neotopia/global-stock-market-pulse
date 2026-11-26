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
| **Yahoo Finance** (data) | Yahoo ToS (read 2026-11-26, legal.yahoo.com/us/en/yahoo/terms/otos): no automated collection without prior permission; no reproduction, distribution or public display of content, data included, without written permission. Developer API terms: Yahoo owns API output, no sharing or income from it. Personal storage not expressly allowed | Primary (partial read) | Neon | Derived metrics only |
| **GLEIF** | LEI data under CC0 1.0 (LEI Data Terms of Use, read 2026-11-26); ISIN → LEI page states no separate licence and links to those terms; conditions: no endorsement implied, no GLEIF logo, no circumventing access restrictions | Primary | Neon (+ `data/` cache) | Yes |
| **iShares / BlackRock holdings file** | Data may not be reproduced or redisseminated without prior written permission. Site terms page not found on 2026-11-26 (ishares.com/uk/individual/en/terms-and-conditions: 404); automated download not assessed | Primary (fund pages, earlier) | Neon (+ `data/` cache) | No raw file; derived metrics only |
| **SSGA / SPDR holdings files** | Copyright protected; European terms prohibit reproduction or distribution without permission; US terms of use (read 2026-11-26, ssga.com/us/en/individual/terms-of-use): content may not be reproduced, copied or transmitted without State Street's written consent | Primary | Neon and `seeds/tickers.csv` (in git) | **Open decision** (section 4) |
| **Finviz** (via `finvizfinance`) | Terms reportedly prohibit automated scraping; both terms URLs returned 404 on 2026-11-26, author must read | Secondary | Neon (`ticker_news_raw`) | No; **open decision** (section 4) |
| **Wikipedia** (S&P 500 fallback) | CC BY-SA, attribution required | Primary (general) | Neon | Yes, with attribution |
| **Stooq** | Described as free for non-commercial use; API key now reported for scripted downloads; low daily quota; data may fall under exchange terms. stooq.com/terms.html returned an empty body to automated reading on 2026-11-26, author must read | Secondary | Neon (cross-check only) | No; derived checks only |
| **ECB Data Portal** (€STR) | ECB statistics usage policy (read 2026-11-26): free access and reuse, source credited, statistics not altered; third-party or confidential data excluded. Data Portal terms page returned 503 | Primary (partial read) | Neon | Derived metrics, source quoted |
| **FinanceDatabase** | MIT licence | Primary (package metadata) | Neon (+ `data/` cache) | Yes, keeping the licence notice |
| **dlt** | Apache 2.0 (LICENSE.txt in dlt-hub/dlt, read 2026-11-26) | Primary | — | Code: yes |
| **MetricFlow** | Apache 2.0 from version 0.209.0 (October 2025); earlier versions BSL or AGPL | Primary (dbt Labs) | — | Code: yes; pin ≥ 0.209.0 |
| **Claude (subscription)** via Claude Desktop / Claude Code and the MCP server | Consumer subscription terms; no paid API used (decision of 2026-11-26) | To check | KID facts in `seeds/etf_pea.csv` | Extracted facts: yes |
| **MCP Python SDK** | MIT (LICENSE in modelcontextprotocol/python-sdk, read 2026-11-26) | Primary | — | Code: yes, keeping the notice |
| **Neon** | Free tier, provider terms | — | Hosts all data | No (private database) |
| **Alpha Vantage, EODHD, OpenBB** | Post-MVP | Not checked | — | — |

### 1.1 Compliance gate G1–G8 (lot L0d)

Prepared 2026-11-26 by web reading only (no data file downloaded).
Status of every item: **Proposed — awaiting author**. Nothing is cleared
until the author says yes.

| Item | Page read | Summary | Proposed verdict | Blocks | Fallback |
|---|---|---|---|---|---|
| G1 Yahoo Finance | legal.yahoo.com/us/en/yahoo/terms/otos/index.html; …/product-atos/apiforydn/index.html | Automated collection needs prior permission; reproduction and public display of data need written permission; personal storage not expressly allowed. Only the first third of the ToS was read verbatim | Unclear (no for any public raw output) | S2, S3, S7 | Keep derived metrics only in public; author decides whether personal use is acceptable; Alpha Vantage / EODHD free tiers |
| G2 iShares holdings file | Site terms URL returned 404 | Fund pages (earlier read) forbid reproduction without permission; automated download not assessed | Unclear | S4 | Manually downloaded file, kept in `data/` |
| G3 Stooq | stooq.com/terms.html returned an empty body | Not read | Unclear — author must read | S6b | Alpha Vantage |
| G4 Finviz | Both terms URLs returned 404 | Not read; third-party reports say scraping is prohibited | Unclear (likely no) — author must read | Any new Finviz use; existing calls if no | Volatility computed from yfinance prices; drop news |
| G5 SSGA US | ssga.com/us/en/individual/terms-of-use | Content may not be reproduced or transmitted without written consent | No (for the public seed) | `seeds/tickers.csv` in git | Move the seed to Neon only |
| G6 dlt, MCP Python SDK | GitHub LICENSE files | dlt Apache 2.0; MCP Python SDK MIT | Yes | S2, L6a | — |
| G7 GLEIF ISIN → LEI | gleif.org ISIN → LEI page; LEI Data Terms of Use | CC0, no attribution required; no endorsement, no logo, no circumventing access restrictions | Yes (CC0 wording seen only in a summary: confirm) | S5b | ISIN prefix country with a quality message |
| G8 ECB €STR | ECB statistics usage policy page | Free reuse with source credited and figures unaltered; Data Portal terms page returned 503 | Yes (source "ECB statistics" quoted) | S15 | 0 % risk-free rate with a quality message |

**Author must read** (automated reading failed or was partial):

- https://stooq.com/terms.html (G3)
- https://finviz.com/help/terms-conditions.ashx or the terms link in the finviz.com footer (G4)
- iShares UK/EU site terms, from the footer of www.ishares.com (G2)
- https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html, full text (G1)
- https://data.ecb.europa.eu/help/terms-use (G8, optional)
- https://www.gleif.org/en/meta/lei-data-terms-of-use, CC0 clause (G7)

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

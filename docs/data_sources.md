# Data sources — current state and plan

Companion to [roadmap.md](roadmap.md). Describes where each piece of data
comes from, how it is loaded, what can break and how it is detected. The
step specifications (section 9) describe what each step does; their
state and order are tracked only in [roadmap.md](roadmap.md), the plan.

---

## 1. Current state (`load_data.py`)

| Source | Provides | Method | Frequency | Fallback |
|---|---|---|---|---|
| SSGA (SPDR Excel files XLK, XLF, XLV, XLY, XLE) | Top 5 US stocks per sector | `requests` + `pd.read_excel` | When `seeds/tickers.csv` is older than 30 days | Wikipedia S&P 500 list (alphabetical) |
| Finviz (`finvizfinance`) | 5 most volatile stocks, 5 "Strong Buy", news | Screener | Every run | Skipped with a warning |
| yfinance | Adjusted OHLCV prices, rolling 2 years | One `yf.download` call | Every run (table dropped and fully reloaded) | None: the run stops |

Gaps for the PEA universe: US-centred, no incremental loading, no source
for ISIN, PEA eligibility or ETF expense ratio.

---

## 2. yfinance test on European assets (2026-11-26)

Tested on LVMH, SAP, ASML, Enel, Novo Nordisk and three Amundi ETFs
(CW8, PE500, EWLD).

| Field | European stocks | ETFs | Verdict |
|---|---|---|---|
| Name, country, sector, currency, exchange | Filled | Country and sector empty | Reliable for stocks |
| Market cap, P/E, dividend yield, net margin, debt/equity, ROE | Filled for all 5 | P/E only | Reliable for large caps |
| ISIN (`Ticker.isin`) | **Wrong** (LVMH → a Canadian ISIN) or missing | Missing | **Unusable** |
| Expense ratio (`netExpenseRatio`) | — | 2 of 3 ETFs | Unreliable |
| Assets under management (`totalAssets`) | — | 1 of 3 ETFs | Unreliable |

Unit pitfalls: `dividendYield` is a percentage (3.29 = 3.29 %) while
`profitMargins` is a ratio (0.137 = 13.7 %); `debtToEquity` is a
percentage (53 = 0.53). Normalised in dbt staging.

Conclusion: yfinance is enough for prices and stock fundamentals. ISIN,
universe and ETF characteristics must come from elsewhere.

---

## 3. Target sources

### 3.1 yfinance — prices and corporate actions

- **Data**: unadjusted OHLCV (`auto_adjust=False`), `Adj Close`,
  dividends and splits (`Ticker.actions`), FX rates (`EURUSD=X`…).
- **Tables**: `prices_daily_raw`, `corporate_actions_raw`, `ingestion_state`.
- **Method**: incremental, batches of 50, see section 10 for cadence.
- Storing unadjusted prices plus events avoids rewriting the whole adjusted
  history after each dividend; adjustment is computed in dbt.

### 3.2 yfinance — stock fundamentals (weekly)

- **Fields**: `marketCap`, `trailingPE`, `forwardPE`, `dividendYield`,
  `profitMargins`, `debtToEquity`, `returnOnEquity`, `sector`, `country`,
  `currency`.
- **Table**: `fundamentals_snapshot_raw`, one row per stock and
  `snapshot_date`, appended, never overwritten, so values can be followed
  over time.
- **Method**: first scheduled run of the week, batches of 50 with pauses
  (`Ticker.info` makes one call per stock).
- **Mart**: `fundamentals_latest`, last known value per stock.

### 3.3 STOXX Europe 600 composition (quarterly)

- **Data**: ISIN, name, country, sector, exchange, weight.
- **Source**: the public holdings file of an ETF that **physically**
  replicates the STOXX 600 (a synthetic ETF publishes its collateral
  basket, not the index). Same technique as `_fetch_spdr_holdings()`.
- **Storage**: loaded into Neon (`stoxx600_composition_raw`, one version per
  `as_of_date`). **Not committed to the public repo** (see data_governance.md).
- **Method**: `refresh_stoxx600()`, triggered when the stored version is
  older than 95 days; the previous version is kept if the download fails.
- **Checks**: 590–610 rows, valid ISIN format (12 characters, check digit),
  less than 10 % of rows changed between versions.
- **Cross-check**: ISIN and exchange compared with FinanceDatabase.

### 3.4 ISIN → yfinance ticker mapping

- Built from the exchange in the composition file: `XPAR` → `.PA`,
  `XETR` → `.DE`, `XAMS` → `.AS`, `XMIL` → `.MI`, `XMAD` → `.MC`,
  `XBRU` → `.BR`, `XLIS` → `.LS`, `XHEL` → `.HE`, `XSTO` → `.ST`,
  `XCSE` → `.CO`, `XOSL` → `.OL`, `XWBO` → `.VI`, `XDUB` → `.IR`,
  `XWAR` → `.WA`.
- `seeds/ticker_mapping_overrides.csv` for special cases (e.g. `NOVO-B.CO`,
  multiple share classes).
- **Check**: each ticker returns a price over the last 7 days and a
  `longName` close to the source name.

### 3.5 PEA eligibility (computed)

- Rule: registered office in the EU or EEA and subject to corporate income
  tax → eligible.
- **Legal head-office country: GLEIF** (section 4). Primary source.
- Cross-checks: ISIN country prefix (country where the security is
  registered, not always the head office), composition file country,
  yfinance `country`. Any disagreement is flagged in `data_quality`.
- Corporate income tax: no automated source; true by default for a
  European company, exceptions in overrides.
- `seeds/pea_overrides.csv` (`isin`, `pea_eligible`, `checked_on`, `note`)
  for cases checked by hand on the Boursobank product page; takes priority
  over the rule.

### 3.6 PEA-eligible ETFs (manual)

- **Seed** `seeds/etf_pea.csv`: `ticker`, `isin`, `name`, `benchmark`,
  `expense_ratio`, `distribution`, `replication`, `issuer`, `currency`,
  `checked_on`.
- **Values**: extracted from each ETF's key information document (KID, PDF)
  in a Claude Code session (subscription, no API), then reviewed by hand.
  No scraping of third-party sites.
- **Automatic complement**: prices and assets under management from
  yfinance when available.
- **Check**: dbt test flags rows checked more than a year ago.

---

## 4. Tools adopted

| Tool | Role | What it does not do |
|---|---|---|
| **dlt** (open-source Python library) | Loading into Neon: incremental (remembers the last date per ticker), merge, schema, state, retries | Does not extract data: a small function calls yfinance and yields rows to dlt |
| **FinanceDatabase** (GitHub JerBouma) | ISIN, exchange, country and Yahoo ticker for ~300,000 symbols; cross-checks the composition file and the ISIN → ticker mapping | Does not decide PEA eligibility |
| **ECB Data Portal** | €STR daily rate (default risk-free rate) | Behind gate G8 |
| **GLEIF** (official LEI registry) | Legal head-office country per company; ISIN → LEI mapping as a daily CSV, plus an API | Says nothing about corporate tax or ETFs |
| **Claude Code session** (subscription) | Reads ETF KIDs and fills expense ratio, benchmark, replication and distribution | No script, no API key; every row reviewed by hand |
| **MCP server** (`mcp` Python SDK) | Exposes the agent's tools to Claude Desktop / Claude Code | The model runs on the subscription, not on the paid API |
| **MetricFlow** (dbt's semantic layer engine) | Metrics defined in YAML inside the dbt project, queried with `mf query` | No hosted API without dbt Cloud; not needed here |

---

## 5. Alternatives to yfinance and cross-check

Expected volume: ~650 tickers per run for prices, ~650 per week for
fundamentals. `yf.download` accepts a list of tickers in one Python call
but sends one request per ticker internally. Dashboards read Neon and never
call Yahoo.

**Why yfinance as primary and Stooq as check, not the reverse**: Stooq
only provides prices; yfinance also provides dividends, splits, FX,
fundamentals and partial ETF data, with better European ticker coverage.

| Source | Free quota | Europe on free tier | Planned use |
|---|---|---|---|
| yfinance | Undocumented | Good | **Primary** |
| Stooq | Low daily quota; API key now reported for scripted downloads | Major exchanges | **Cross-check**, subject to test F3 |
| Alpha Vantage | 25/day, 5/min | Probable, untested | Post-MVP second check |
| Twelve Data | 8/min, 800/day | Apparently not (mostly US) | Not used |
| Financial Modeling Prep | 250/day | No (US only) | Not used |
| EODHD | ~20/day | Very good (paid) | Post-MVP paid fallback |
| OpenBB | — | Depends on providers | Post-MVP |

**Stooq cross-check**: on each scheduled run, 20 random tickers, closing
price compared over the last 5 sessions, stored in
`stooq_check_results`. Gap > 1 % → status `divergent`
in `data_quality` and the ticker is listed for manual review and full
reload.

Value: catches isolated outliers or missing days that dbt tests miss.
Limit: no protection if yfinance breaks (Stooq covers neither the whole
universe nor fundamentals). Moderate robustness gain, low cost.

**Late corrections by Yahoo**: each run re-reads the last 5 sessions. An
older correction needs a full reload of the ticker (`--full-refresh`),
triggered by a Stooq gap or a manual check.

---

## 6. yfinance weaknesses and fixes

Price errors (outliers, missing days, wrongly applied splits, misdated
dividends) are known issues regularly reported by yfinance users. "Step"
refers to section 9.

| Weakness | Impact | Fix | Step |
|---|---|---|---|
| Unofficial API, may change or block | Pipeline broken | History kept in Neon, never dropped (incremental dlt load); alert if 0 rows loaded | S3 |
| | | EODHD as paid fallback | Post-MVP |
| Undocumented rate limits, cloud IPs throttled | Random failures | Batches, pauses, retries, `ingestion_state`; twice-weekly cadence; local first load | F1, S2, S3 |
| Wrong or missing ISIN | Identification impossible | ISIN from the composition file, cross-checked with FinanceDatabase and GLEIF | S4, S5, S5b |
| Price errors | Wrong returns | dbt tests (move > 50 % with no event, missing days) | S8 |
| | | Stooq cross-check, full reload on gap | S6b |
| Late corrections by Yahoo | History frozen on a value since corrected | Re-read last 5 sessions; `--full-refresh` on gap | S3, S6b |
| Fundamentals: current value only | No analysis over time | Dated weekly snapshot | S7 |
| Fundamentals: opaque definitions | Fragile comparisons | Definition and limit per field, shown with the value | S10 |
| Unreliable dividends | Misleading yield | Status `estimated` and a systematic message | S10 |
| Inconsistent units | Wrong metrics, no visible error | Normalisation in `stg_fundamentals`, range tests | S8 |
| Yahoo's own sector classification | Inconsistent with the index | Composition file sector first; yfinance as cross-check, disagreement flagged | S4, S8 |
| ETFs: expense ratio, AUM, benchmark incomplete | Costs not comparable | Seed filled from KIDs in a Claude Code session, reviewed by hand; missing field flagged | S6, S10 |
| Incomplete data in general | Biased rankings | Completeness measure, exposure threshold | S9 |

---

## 7. Universe completeness

| Risk | Fix | Step |
|---|---|---|
| STOXX 600 does not cover every PEA-eligible stock | Accepted for the MVP; PEA-PME post-MVP | Post-MVP |
| Same stock listed on several exchanges | One primary listing per ISIN (the source file's) | S5 |
| Renamed or delisted tickers | Marked inactive after 5 failures, quarterly review | S3, S4 |
| Survivorship bias in history | Keep every quarterly composition version; message on long-range analyses | S4, S10 |
| Composition revised every quarter | Automatic refresh with change-size check | S4 |

---

## 8. Data quality and messages

Goal: every value shown (dashboard or agent) says where it comes from,
whether it is reliable and why. These are **data**, not code comments:
they live in a table and seeds, and the display reads them.

**8.1 Table `data_quality`** (dbt model, separate from the marts):

| Column | Content |
|---|---|
| `ticker` | Asset |
| `field` | e.g. `close`, `dividend_yield`, `sector`, `expense_ratio` |
| `as_of_date` | Date the status applies to |
| `source` | e.g. `yfinance`, `stoxx600_file`, `gleif`, `etf_kid`, `manual` |
| `status` | See 8.2 |
| `message_code` | Key into the message catalogue |

Marts stay unchanged; the display joins `data_quality` on `ticker` and
`field`. A value with no row in `data_quality` is treated as `reported`.

**8.2 Statuses**

| Status | Meaning |
|---|---|
| `verified` | Cross-checked (Stooq, GLEIF, source file) or checked by hand |
| `reported` | Raw source value, not cross-checked |
| `estimated` | Approximate by nature (e.g. dividend yield) |
| `divergent` | Sources disagree, to be checked |
| `missing` | Absent at the source |
| `stale` | Not updated for longer than expected |

**8.3 Message catalogue** `seeds/data_quality_messages.csv`
(`message_code`, `field`, `status`, `message`), for example:
- `dividend_yield` / `estimated` → "Estimate from Yahoo Finance based on
  recent dividends; may differ from the dividend actually paid."
- `sector` / `divergent` → "Sector from the index composition; Yahoo
  Finance reports a different sector."
- `expense_ratio` / `missing` → "Expense ratio not found in the issuer's
  document."
- `trailing_pe` / `reported` → "P/E computed by Yahoo Finance over the
  last 12 months; definition not published."
- `price_history` / `reported` → "History limited to companies in the
  index today (survivorship bias)."

**8.4 Manual check log** `seeds/manual_checks.csv`
(`ticker`, `field`, `checked_on`, `value_seen`, `result`, `note`). A manual
check turns the value into `verified`.

**8.5 Display**: next to each value, the quality is shown either as a
**text column** (e.g. "Estimate") or as a **tooltip** carrying the full
message. In Metabase, a text column is the default; a tooltip is used where
the visualisation supports it. The agent receives the status and message
with each result and must quote them.

---

## 9. Step specifications

What each step does. Lots, order, dependencies and state are in
[roadmap.md](roadmap.md), section 1.

**V0.0 — Feasibility**
- **F1** yfinance from GitHub Actions on 650 tickers: failure rate,
  duration, rate-limit errors.
- **F2** MetricFlow on Neon: one semantic model, one metric, `mf query`.
- **F3** Stooq: API key requirement, quota, terms of use.

**V0.0 — Compliance gate (blocking)**

Each item is read on the provider's own page and recorded in
[data_governance.md](data_governance.md). A "no" stops the steps listed
until the source is replaced or the use is changed.

- **G1** Yahoo Finance terms: personal storage of prices allowed;
  confirms derived metrics only in any public output. Blocks: S2, S3, S7.
- **G2** iShares holdings file terms: personal automated download
  allowed. Blocks: S4. Fallback: another physically replicating STOXX 600
  ETF, or a manually downloaded file.
- **G3** Stooq terms (stooq.com/terms.html): automated cross-check
  allowed. Blocks: S6b. Fallback: Alpha Vantage.
- **G4** Finviz terms (finviz.com/help/terms-conditions.ashx):
  automated screener and news access. Blocks: any new Finviz use; if
  prohibited, existing calls are removed (see data_governance.md, section 4).
- **G5** SSGA US terms: keeping top holdings in `seeds/tickers.csv` in a
  public repo. If not allowed, the seed moves to Neon only.
- **G6** Licences of dlt and of the MCP Python SDK. Blocks: S2 (dlt),
  L6a (MCP server).
- **G7** GLEIF terms of the ISIN → LEI file confirmed (data is CC0).
  Blocks: S5b.
- **G8** ECB Data Portal terms for the €STR series (reuse of ECB
  statistics). Blocks: S15. Fallback: 0 % risk-free rate with a quality
  message.

**V0.1 — PEA universe with prices**
- **S1** Create `ingest/` and move code per source (`yahoo_prices.py`,
  `yahoo_fundamentals.py`, `stoxx600.py`, `spdr.py`, `finviz.py`);
  `load_data.py` becomes the orchestrator. No behaviour change.
- **S2** Install dlt, configure the Neon destination (`DATABASE_URL`
  or a git-ignored `.dlt/secrets.toml`), write a dlt resource for yfinance
  prices in batches of 50.
- **S3** Incremental prices with dlt: date cursor,
  `write_disposition="merge"`, key `(ticker, date)`, re-read last
  5 sessions. History never dropped; workflow fails if 0 rows loaded;
  ticker inactive after 5 failures; `--full-refresh <ticker>` option.
- **S4** Download and validate the STOXX 600 composition into Neon:
  ISIN and sector from this file take priority over yfinance; every
  quarterly version kept.
- **S5** ISIN → ticker mapping: FinanceDatabase + exchange suffix table,
  cross-checked with the composition file; verification script.
- **S5b** Legal head-office country from the GLEIF ISIN → LEI file and
  LEI records, stored in `dim_asset`; disagreements with the ISIN prefix
  written to `data_quality`.
- **S6** PEA ETF seed (15–30 rows): KIDs read in a Claude Code session,
  manual review, then PEA overrides.
- **S8c** `dim_asset`: union of indices, STOXX 600 stocks and ETFs; PEA
  eligibility macro (`is_pea_eligible`) with `pea_overrides.csv` taking
  priority; tests: unique ticker and ISIN, accepted `asset_type`, ETF
  expense ratio not null, no UK or CH row eligible.
- **S8a** Staging models for prices, corporate actions, composition and
  ETFs, with tests: move > 50 % with no event, missing days, accepted
  values, no UK or CH row with `pea_eligible = true`.

**V0.2 — Long-term metrics and data quality**
- **S6b** Stooq cross-check on 20 random tickers per run; gap > 1 % →
  `divergent` and full reload of the ticker.
- **S7** Weekly fundamentals snapshot in the first run of the week.
- **S8b** `stg_fundamentals`: unit normalisation, range tests, sector
  disagreement between composition and yfinance.
- **S9** `data_completeness` mart and `dbt source freshness`;
  completeness threshold below which a metric is not exposed.
- **S10** `data_quality` model, `data_quality_messages.csv`,
  `manual_checks.csv`, quality shown as a text column or tooltip in
  dashboards.
- **S11** Platform limit checks after each run (section 10.3).
- **S12** Read-only Neon role for Metabase and every reading tool
  (data_governance.md, section 2.2).

- **S14** `prices_daily_eur`: adjusted prices converted to EUR with the
  daily FX rates loaded by S3 (`EURUSD=X`, `EURGBP=X`, `EURCHF=X`,
  `EURSEK=X`, `EURDKK=X`, `EURNOK=X`, `EURPLN=X`).
- **S15** €STR daily rate from the ECB Data Portal (one small download per
  run, incremental), used as the default risk-free rate.
- **S13** `governance-review.yml`: quarterly GitHub issue with the
  review checklist (data_governance.md, section 5).

Recurring: review data_governance.md every quarter and before any public
sharing.

Finviz and SSGA stay in place for the existing US dashboards.

---

## 10. Refresh cadence and resource use

### 10.1 Cadence

| Data | Cadence | Trigger |
|---|---|---|
| Prices, corporate actions, FX | **Twice a week** (Monday and Wednesday, 22:30 UTC) | Scheduled + manual (`workflow_dispatch`) before any investment decision |
| Fundamentals | Weekly (Monday run) | Same workflow |
| STOXX 600 composition, GLEIF mapping | Quarterly | Age check inside the run |
| ETF seed | Rare | Manual |

Long-term analysis does not need daily prices on the day: an incremental
run on Monday and Wednesday still stores every daily price. Fewer runs
mean fewer requests to Yahoo (~1,300 per week instead of ~3,250) and less
risk of being throttled.

Why Monday and Wednesday: investment decisions are taken mid-week
(Tuesday to Thursday), weekend consultation is a light review where a
delay does not matter. Freshness on a decision day:

| Consulted on | Latest close | Delay without manual run |
|---|---|---|
| Tuesday | Monday | 0 |
| Wednesday (daytime) | Monday | 1 day (Tuesday) |
| Thursday | Wednesday | 0 |
| Weekend (review) | Wednesday | 2 days (Thursday, Friday), accepted |

**Before buying, a manual run brings data up to the previous close**
(incremental, ~1–3 minutes). Prices are end-of-day only: the live price
for an order is the one shown by the broker.

22:30 UTC falls after both the European (16:30 UTC) and US (21:00 UTC,
winter time) closes. The existing US whale signals follow the same
cadence; their history stays daily.

### 10.2 Avoiding unnecessary calls

- Incremental only: a ticker already loaded up to the last trading day is
  skipped, no request sent.
- No run on exchange holidays (calendar check before downloading).
- Composition and GLEIF files downloaded only when the stored version is
  out of date, not on every run.
- **Two kinds of run**:

  | Run | What it downloads | Where | Expected duration |
  |---|---|---|---|
  | First full load | 5 years × ~650 tickers (~820,000 rows) | Once, locally | ~5–15 min |
  | Regular run (scheduled or manual) | Only the sessions missing since the last load, plus the last 5 re-read | GitHub Actions | ~1–3 min |
  | Single-ticker reload (`--full-refresh`) | 5 years for one ticker | Local or CI | Seconds |

  Durations are estimates, confirmed by test F1. A new ticker added to the
  universe gets its 5-year history in the next regular run.
- Small batches with pauses, spread over the run, and a client-side cap
  of ~60 requests per minute. Batch size is a setting (default 50), tuned
  after test F1: larger batches do not reduce the number of requests
  (one per ticker) and only make bursts bigger.
- Manual runs reuse the same incremental logic: running twice in a row
  sends almost no request the second time.

### 10.3 Platform limits

After each run, a step writes usage to the GitHub Actions job summary and
raises a warning when a threshold is reached:

| Platform | Limit (free tier, to re-check) | Check | Warning at |
|---|---|---|---|
| Neon storage | 0.5 GB | `pg_database_size()` | 70 % (warning), 90 % (workflow fails) |
| Neon compute | Monthly compute-hours quota | Neon consumption API (needs an API key secret) | 70 % |
| GitHub Actions | Free for public repositories on standard runners | Run duration | > 20 min |

---

## 11. Terms of use and data protection

Moved to [data_governance.md](data_governance.md), the living register of
licences, terms, storage and sharing rules, reviewed every quarter.

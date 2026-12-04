# Metrics (L5 semantic layer)

The PEA metrics are defined once, in MetricFlow (`models/semantic/_semantic.yml`). The
MCP agent and anyone else should query them with `mf query`. They describe and compare
assets on explicit criteria. They never recommend a purchase.

## How it is built

| Piece | Role |
|---|---|
| `metricflow_time_spine` | Daily spine (2020–2027) that MetricFlow requires (column `date_day`). |
| `sem_asset_month` | One row per stock or ETF and **month-end date** (`metric_date`, the last EUR price of the month; the current month uses the latest price). Holds the windowed performance, risk, liquidity and cost values. |
| `sem_fundamentals_asof` | Same grain, stocks only: fundamentals **as known at `metric_date`**. |
| `dim_asset` (semantic model `asset`) | Dimensions: `name`, `asset_type`, `sector`, `country`, `legal_country`, `pea_eligible`. |

**Why the windowed computations are in dbt models:** MetricFlow cannot express
path-dependent or windowed statistics natively (drawdown, Sharpe or Sortino over a
trailing window, or volatility over a fixed number of returns). These are computed in
SQL in `models/semantic/`. MetricFlow exposes each column as a simple measure
(`agg: average`). Queried per `asset` and `metric_time__day`, a metric returns exactly
the stored value. Grouped by `asset__sector` and similar, it returns an unweighted mean
across assets.

Example:

```bash
mf query --metrics return_ann_3y,sharpe_3y,pe_ratio --group-by asset,metric_time__day \
  --where "{{ Entity('asset') }} = 'AIR.PA'" --order -metric_time__day --limit 1
```

## Parameters and named variants

Each parameter choice is a separate metric name, so the agent can list them with
`mf list metrics`. The metric `config.meta` records `window_years`, `frequency`,
`risk_free`, `is_default_variant` and `quality_message`.

| Parameter | Values | Default |
|---|---|---|
| Window | 1, 3, 5 years (`_1y`, `_3y`, `_5y`) | **3 years** |
| Risk-free rate | €STR (no suffix) or 0 % (`_rf0`) | **€STR** |
| Return frequency | monthly | **monthly** |

The **daily** return frequency is not implemented yet. Every metric uses monthly
returns.

## Definitions

All prices are adjusted closes in EUR (`prices_daily_eur.adj_close_eur`, ECB FX
first). `c_m` is the close at month-end m, and `r_m = c_m / c_{m-1} - 1`, set only when
month m-1 directly precedes m. `rf_m` is the €STR interest accrued between the two
month-end dates: `rf_daily_rate × calendar days`, simple interest, ACT/360. A window
of N years uses the 12N monthly returns that end at `metric_date`. **It is null unless
all 12N consecutive months are present.**

| Metric | Formula | Notes |
|---|---|---|
| `return_ann_Ny` | `(c_end / c_start)^(365.25 / days) - 1`, with `c_start` taken N×12 month-ends earlier | Annualised total return, using exact days. Default variant for every N. |
| `volatility_ann_Ny` | `stddev_samp(r_m) × √12` | |
| `max_drawdown_Ny` | `min(c_k / max(c_j, j ≤ k) − 1)` over the 12N+1 month-end closes | 0 or negative. Uses monthly closes, so it understates falls within a month. |
| `sharpe_Ny[_rf0]` | `mean(r_m − rf_m) × 12 / volatility_ann` | rf = €STR, or 0 for `_rf0`. |
| `sortino_Ny[_rf0]` | `mean(r_m − rf_m) × 12 / (√mean(min(r_m − rf_m, 0)²) × √12)` | Downside deviation only, with the risk-free rate as target, averaged over all months. |
| `calmar_Ny` | `return_ann_Ny / abs(max_drawdown_Ny)` | Null when the drawdown is 0. |
| `avg_traded_value_eur_1m` | mean over the calendar month of `adj_close_eur × volume` | Liquidity. The adjusted close approximates the traded price. |
| `expense_ratio` | ETF ongoing charges (fraction), from `dim_asset` | Current value only, not historised: the same value at every date. |
| `pe_ratio` | Yahoo trailing P/E | As known at the date. |
| `dividend_yield` | Yahoo dividend yield, an **estimate** (fraction) | As known at the date. |
| `net_margin` | Yahoo `profitMargins` (fraction) | As known at the date. |
| `debt_to_equity` | Yahoo `debtToEquity / 100` (0.8 = 80 %) | As known at the date. |

### Limits and biases

- **Look-ahead bias:** fundamentals come from the last `stg_fundamentals` snapshot with
  `snapshot_date <= metric_date`, never a later one. Dates before the first snapshot
  have null fundamentals. Today there is one snapshot (2026-11-28), so only the
  Nov-2026 and Dec-2026 month-ends have values. Enforced by
  `tests/assert_semantic_fundamentals_no_lookahead.sql`.
- **Survivorship bias:** the price history only covers companies in the index today.
  Every metric over 3 years or more carries `quality_message: price_history_survivorship`
  in its metadata: *History limited to companies in the index today (survivorship
  bias).*
- **5-year window:** EUR prices start on 2021-11-29, so `_5y` values exist only for the
  latest month-ends.
- **Tracking difference (ETFs): not available.** It needs each ETF's benchmark as a
  net total-return series. The index tickers we hold are price indices, so a comparison
  would overstate the difference by the dividends. The metric will be added once a
  total-return benchmark series is ingested.
- Values from Yahoo (P/E, yield, margin, debt/equity) are as Yahoo reports them. Their
  quality messages are in `data_quality`.

### Differences with `mart_pea_overview` (L5d)

| Overview column | Semantic metric | Difference |
|---|---|---|
| `return_3y_eur` (total, daily anchors) | `return_ann_3y` | The semantic metric is annualised and anchored on month-ends. |
| `volatility_1y` (daily log returns × √252) | `volatility_ann_1y` | The semantic metric uses monthly simple returns × √12. |
| `max_drawdown_3y` (daily closes) | `max_drawdown_3y` | The semantic metric uses month-end closes, so its drawdown is smaller or equal. |

## Validation

`tests/python/test_semantic_metrics.py` runs `mf query` on AIR.PA, SAP.DE and AZN.L
(a London line priced in pence) for every default metric. For CW8.PA (an ETF) it
covers the expense ratio and the returns. Each value is compared with a hand-written
single-ticker SQL query on `prices_daily_eur`, `stg_fundamentals` and `dim_asset`
(relative tolerance 1e-6). The offline tests check the metadata: the defaults and
the survivorship message. The Neon tests are skipped without `DATABASE_URL`.
The non-default variants (`_1y`, `_5y`, `_rf0`) answer through `mf query`, but only
their shared code path is checked against SQL, not each variant.

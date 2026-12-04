# Global Stock Market Pulse

![dbt CI](https://github.com/Neotopia/global-stock-market-pulse/actions/workflows/dbt-ci.yml/badge.svg)

A daily pulse on global stock markets: world indices, US sector movers and
unusual-volume signals, refreshed automatically and shown in a Metabase dashboard.

Built to practise a full data pipeline end to end — ingestion, warehouse,
transformation, testing, orchestration and BI — on a topic I follow.

## Stack

```
yfinance + Finviz + SPDR → Python → PostgreSQL (Neon) → dbt → Metabase
                                    ↑ GitHub Actions, Monday and Wednesday
```

```mermaid
flowchart LR
    S[yfinance · Finviz · SPDR] --> B[(Bronze<br>raw tables)]
    B --> SV[Silver<br>stg_stock_prices]
    SV --> G[Gold<br>dbt marts]
    G --> M[Metabase]
    G --> BT[backtest.py] --> G
```

## What it answers

| Mart | Question |
|------|----------|
| `index_performance` | How are 5 regional benchmarks (S&P 500, CAC 40, FTSE 100, Nikkei 225, Sensex) doing over 1 day, YTD and 2 years? |
| `sector_top_movers` | Which US stocks moved most this week, per sector? |
| `whale_signals` | Which US stocks traded at more than 2.5× their 20-day average volume? |
| `backtest_summary` | Did those volume spikes lead to returns above the S&P 500? |

Returns are close-to-close, not averages of daily closes.

## Dashboard

Metabase runs locally on the private Neon database. Screenshots are not
published: they would show Yahoo Finance values, which may not be
redistributed.

## Volume spikes: a hypothesis, tested

A volume spike *may* reflect large institutional orders — it can also be
news, an index rebalance or earnings. `backtest.py` checks whether it carries
any signal: entry at the next open, exit after 3, 5 or 10 trading days,
compared with S&P 500 buy-and-hold over the same window.

On about 190 trades per holding period, alpha is positive but modest, and
strongest at 10 days. That is a result on a small US universe over 2 years,
not a trading strategy.

## Run it

Requires Python 3.11+ (the version CI uses; dlt does not install on 3.9) and a PostgreSQL database (a free [Neon](https://neon.tech) project works).

```bash
pip install -r requirements.txt
cp .env.example .env          # set DATABASE_URL
python3 load_data.py          # rolling 2-year window
python3 load_data.py --dlt-prices   # incremental long-term prices (dlt, dataset pea_raw)
dbt deps && dbt seed
dbt run --exclude backtest_summary
python3 backtest.py
dbt run --select backtest_summary && dbt test
```

dbt reads `~/.dbt/profiles.yml` (profile `analytics_mvp`). The scheduled
[refresh workflow](.github/workflows/refresh-data.yml) runs the same steps
with a `DATABASE_URL` repository secret, on Monday and Wednesday at 22:30 UTC.

The dlt step reads `DATABASE_URL`, or else `.dlt/secrets.toml`
(`[destination.postgres.credentials]`). Like `.env`, that file holds a
password and is git-ignored: never commit it.

## PEA-eligible Europe (in progress)

A second pipeline covers the STOXX Europe 600 and a hand-checked list of
PEA-eligible ETFs: incremental prices with dlt (`pea_raw` schema), ISIN and
legal-country mapping (GLEIF), weekly Yahoo fundamentals, the ECB €STR rate,
`dim_asset` with a PEA eligibility rule plus hand overrides
(`seeds/pea_overrides.csv`), prices converted to EUR (`prices_daily_eur`), and
`data_quality` / `data_completeness` tables saying how far each value can be
trusted. Descriptive only: it ranks and compares, it never recommends.

## Data sources

| Data | Source |
|---|---|
| Prices, returns, risk measures, traded value | Yahoo Finance prices, converted to EUR with ECB reference rates (Yahoo Finance as fallback) |
| Risk-free rate (Sharpe, Sortino) | €STR, ECB |
| P/E, dividend yield, net margin, debt/equity | Yahoo Finance |
| ETF expense ratio and characteristics | issuer documents (KID) |
| Index composition (universe, sector, country) | iShares STOXX Europe 600 holdings |
| ISIN and legal country | GLEIF |

The PEA agent's disclaimer cites, for each ranking, the sources of the metrics it
returns (`mcp_server/rules.py`); the dashboards use the same list.

## PEA agent: why `ask_user` takes 2 to 6 options

The agent asks clarifying questions through `ask_user`, which shows the options as a
choice (MCP elicitation) or in chat. It refuses fewer than 2 options: a single option
is not a question, so the agent should state its assumption instead. It refuses more
than 6: a longer list is hard to read in a form, pushes the user to pick at random, and
usually means the question is too vague; the agent should narrow it first (for
example by country or sector). The same cap keeps the candidates returned for an
ambiguous company name ("Deutsche") usable as options.

## Next steps

A semantic layer (MetricFlow) on top of the marts, then a PEA overview mart.

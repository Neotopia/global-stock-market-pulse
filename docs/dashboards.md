# Dashboards

Metabase is configured outside the repository. This page says how to build each
dashboard from the dbt marts, so the result can be rebuilt by hand.

## Connection

Metabase connects to Neon with the read-only role `pulse_readonly`
(`scripts/ops/readonly_role.sql`): it can read the marts and cannot write or
create anything. Never connect Metabase with the owner role.

## PEA overview

Source: `public.mart_pea_overview`, one row per STOXX 600 stock and PEA ETF
(617 rows on 2026-12-04). Metric definitions are in the header of
`models/marts/mart_pea_overview.sql`. The dashboard describes and compares on
explicit criteria; it never ranks assets as a recommendation.

### Wording rules

- Titles describe, never advise: "1-year return (EUR)", not "Best performers".
- Sorting a table by a column is allowed; no card is titled "top", "best" or "buy".
- Show a disclaimer text card at the top: "Descriptive data for comparison only.
  Not investment advice. Past returns do not predict future returns. Sources: see
  below." and a sources card with the list under "Data sources".

### Data sources

The same list as the agent's disclaimer (`mcp_server/rules.py`) and the README:

| Data | Source |
|---|---|
| Prices, returns, risk measures, traded value | Yahoo Finance prices, converted to EUR with ECB reference rates (Yahoo Finance as fallback) |
| Risk-free rate (Sharpe, Sortino) | €STR, ECB |
| P/E, dividend yield, net margin, debt/equity, market cap | Yahoo Finance |
| ETF expense ratio and characteristics | issuer documents (KID) |
| Index composition, universe, sector, country | iShares STOXX Europe 600 holdings |
| ISIN and legal country | GLEIF |

### Filters (dashboard level)

| Filter | Column | Widget |
| --- | --- | --- |
| Asset type | `asset_type` | dropdown (stock, etf) |
| PEA eligible | `pea_eligible` | dropdown (true, false), default true |
| Country | `country` | multi-select |
| Sector | `sector` | multi-select |
| Listing currency | `listing_currency` | multi-select |

Wire each filter to every card below.

### Cards

1. **Disclaimer** – text card (see wording rules).
2. **Assets in scope** – number: count of rows.
3. **PEA status** – bar: count by `pea_eligible` and `pea_reason`.
4. **Overview table** – table, columns in this order:
   `ticker`, `name`, `isin`, `country`, `sector`, `listing_currency`,
   `pea_eligible`, `pea_reason`, `last_price_date`, `last_price_eur`,
   `return_1y_eur`, `return_3y_eur`, `volatility_1y`, `max_drawdown_3y`,
   `market_cap_eur`, `trailing_pe`, `dividend_yield`, `expense_ratio`.
   Format returns, volatility, drawdown, dividend yield and expense ratio as
   percentages; market cap in compact EUR. Default sort: `name`.
5. **Return vs volatility (1 year)** – scatter: x `volatility_1y`, y
   `return_1y_eur`, series `asset_type`. Tooltip shows `name` and
   `return_1y_eur_quality`.
6. **Return distribution (1 year)** – histogram of `return_1y_eur` by
   `asset_type`.
7. **ETFs** – table filtered on `asset_type = etf`: `ticker`, `name`,
   `pea_eligible`, `pea_reason`, `expense_ratio`, `expense_ratio_quality`,
   `return_1y_eur`, `volatility_1y`.
8. **Quality notes** – table of the `*_quality` columns for the filtered assets
   (see below), so every caveat is visible without hovering.

### Quality text

Every shown value has a `<value>_quality` column, null when the value is plain
raw. The text comes from `data_quality` and `seeds/data_quality_messages.csv`,
with the detail (FX rate and date) in brackets; several messages are joined with
` | `.

| Value | Quality column | Typical message |
| --- | --- | --- |
| `last_price_eur` | `last_price_eur_quality` | FX rate used, stale or missing price, pence glitch fixed |
| `return_1y_eur` | `return_1y_eur_quality` | stale price, pence glitch fixed |
| `return_3y_eur` | `return_3y_eur_quality` | survivorship bias (always), stale price |
| `volatility_1y` | `volatility_1y_quality` | stale price, pence glitch fixed |
| `max_drawdown_3y` | `max_drawdown_3y_quality` | survivorship bias (always) |
| `market_cap_eur` | `market_cap_eur_quality` | missing in the Yahoo snapshot |
| `trailing_pe` | `trailing_pe_quality` | Yahoo definition, or missing |
| `dividend_yield` | `dividend_yield_quality` | Yahoo estimate, or missing |
| `expense_ratio` | `expense_ratio_quality` | missing or old issuer document |
| `sector` | `sector_quality` | Yahoo reports another sector |
| `legal_country` | `legal_country_quality` | GLEIF country differs |

Where a tooltip is possible:

- **Scatter and bar charts**: Metabase shows the row's columns in the hover
  tooltip; add the matching `_quality` column to the query so it appears there.
- **Tables**: Metabase has no per-cell tooltip. Put the `_quality` column right
  after its value (narrow, wrapped text), or rely on card 8.
- **Column descriptions**: the dbt descriptions can be copied into the Metabase
  data model (Admin > Table metadata) so each header shows its definition on hover.

### Known limits

- `market_cap_eur` divides Yahoo's market cap by the FX rate of the latest price.
  Yahoo does not say which unit it uses for London market caps (pounds or pence);
  check a few `.L` lines against the source before relying on them.
- Fundamentals (`market_cap_eur`, `trailing_pe`, `dividend_yield`) are filled
  for stocks only; `expense_ratio` for ETFs only.
- 3-year metrics are null when the price history starts less than 3 years ago.

-- Fundamentals as known at each sem_asset_month date: the last stg_fundamentals
-- snapshot with snapshot_date <= metric_date, never a later one (no look-ahead;
-- enforced by tests/assert_semantic_fundamentals_no_lookahead.sql). Null before
-- the first snapshot. Stocks only.
--   pe_ratio        Yahoo trailing P/E
--   dividend_yield  Yahoo estimate, fraction (0.03 = 3 %)
--   net_margin      Yahoo profitMargins, fraction
--   debt_to_equity  Yahoo debtToEquity / 100 (ratio, 0.8 = 80 %)
{{ config(materialized='table',
          indexes=[{'columns': ['ticker', 'metric_date'], 'unique': true}]) }}

select
    m.ticker,
    m.metric_date,
    m.ticker || '|' || m.metric_date            as asset_month_id,
    f.snapshot_date,
    f.trailing_pe::float8                       as pe_ratio,
    f.dividend_yield::float8                    as dividend_yield,
    f.profit_margins::float8                    as net_margin,
    (f.debt_to_equity_pct / 100)::float8        as debt_to_equity
from {{ ref('sem_asset_month') }} m
join {{ ref('dim_asset') }} a on a.ticker = m.ticker and a.asset_type = 'stock'
left join lateral (
    select * from {{ ref('stg_fundamentals') }} s
    where s.ticker = m.ticker and s.snapshot_date <= m.metric_date
    order by s.snapshot_date desc
    limit 1
) f on true

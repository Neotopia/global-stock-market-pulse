-- PEA overview: one row per dim_asset stock or ETF, for the Metabase PEA dashboard.
-- Describes and compares on explicit criteria; no score, no rank, never advice.
--
-- Metric definitions (all on adjusted EUR closes from prices_daily_eur; named so a
-- later MetricFlow lot can map them one to one):
--   last_price_eur      latest non-null adj_close_eur, on last_price_date.
--   return_1y_eur       last_price_eur / close on the last date <= last_price_date
--                       - 1 year, minus 1. Null when the history starts later.
--   return_3y_eur       same over 3 years, total (not annualised).
--   volatility_1y       sample stddev of daily log returns of the EUR close over
--                       (last_price_date - 1 year, last_price_date], x sqrt(252).
--                       Null with fewer than 200 returns.
--   max_drawdown_3y     min over the last 3 years of close / running max - 1
--                       (0 or negative). Null with less than 3 years of history.
--   market_cap_eur      Yahoo market cap / the FX rate (currency units per 1 EUR)
--                       of the latest EUR price; as Yahoo gives it when EUR.
--   trailing_pe, dividend_yield (fraction): latest Yahoo snapshot, stocks only.
--   expense_ratio       ETF only, from the issuer document (dim_asset).
-- Quality: each <value>_quality column is the data_quality message (with its
-- detail) for that value, null when the value is plain raw. 3-year metrics also
-- carry price_history_survivorship. Several messages are joined with ' | '.
with assets as (
    select ticker, name, isin, asset_type, sector, country, legal_country, currency,
           exchange, expense_ratio, pea_eligible, pea_rule_source
    from {{ ref('dim_asset') }}
    where asset_type in ('stock', 'etf')
),

eur as (
    select ticker, price_date, adj_close_eur, fx_rate, fx_currency
    from {{ ref('prices_daily_eur') }}
    where adj_close_eur is not null and adj_close_eur > 0
),

last_price as (
    select distinct on (ticker)
        ticker, price_date as last_price_date, adj_close_eur as last_price_eur,
        fx_rate, fx_currency
    from eur
    order by ticker, price_date desc
),

first_date as (
    select ticker, min(price_date) as first_price_date
    from eur
    group by ticker
),

anchors as (
    select
        l.ticker,
        (select e.adj_close_eur from eur e
         where e.ticker = l.ticker and e.price_date <= l.last_price_date - interval '1 year'
         order by e.price_date desc limit 1)            as close_1y_ago,
        (select e.adj_close_eur from eur e
         where e.ticker = l.ticker and e.price_date <= l.last_price_date - interval '3 years'
         order by e.price_date desc limit 1)            as close_3y_ago
    from last_price l
),

daily as (
    select
        e.ticker, e.price_date, e.adj_close_eur, l.last_price_date,
        ln(e.adj_close_eur / lag(e.adj_close_eur) over w) as log_return,
        max(e.adj_close_eur) over (w rows between unbounded preceding and current row) as running_max
    from eur e
    join last_price l using (ticker)
    where e.price_date > l.last_price_date - interval '3 years'
    window w as (partition by e.ticker order by e.price_date)
),

risk as (
    select
        ticker,
        case when count(log_return) filter (where price_date > last_price_date - interval '1 year') >= 200
             then stddev_samp(log_return) filter (where price_date > last_price_date - interval '1 year')
                  * sqrt(252) end                         as volatility_1y,
        min(adj_close_eur / running_max - 1)              as max_drawdown_3y_raw
    from daily
    group by ticker
),

fundamentals as (
    select f.ticker, f.snapshot_date, f.market_cap, f.trailing_pe, f.dividend_yield
    from {{ ref('fundamentals_latest') }} f
    join assets a on a.ticker = f.ticker and a.asset_type = 'stock'
),

quality as (
    select q.ticker, q.field,
           m.message || coalesce(' (' || q.detail || ')', '') as text
    from {{ ref('data_quality') }} q
    join {{ ref('data_quality_messages') }} m using (message_code)
),

q as (
    -- one column per field, so each value picks its own message
    select
        ticker,
        max(text) filter (where field = 'close')            as q_close,
        max(text) filter (where field = 'close_eur')        as q_close_eur,
        max(text) filter (where field = 'close_eur_unit')   as q_close_eur_unit,
        max(text) filter (where field = 'price_history')    as q_price_history,
        max(text) filter (where field = 'market_cap')       as q_market_cap,
        max(text) filter (where field = 'trailing_pe')      as q_trailing_pe,
        max(text) filter (where field = 'dividend_yield')   as q_dividend_yield,
        max(text) filter (where field = 'expense_ratio')    as q_expense_ratio,
        max(text) filter (where field = 'sector')           as q_sector,
        max(text) filter (where field = 'legal_country')    as q_legal_country
    from quality
    group by ticker
)

select
    a.ticker,
    a.name,
    a.isin,
    a.asset_type,
    a.country,
    a.legal_country,
    q.q_legal_country                                       as legal_country_quality,
    a.sector,
    q.q_sector                                              as sector_quality,
    a.exchange,
    a.currency                                              as listing_currency,
    a.pea_eligible,
    a.pea_rule_source,
    case a.pea_rule_source
        when 'override'  then 'Manual override (pea_overrides seed)'
        when 'etf_claim' then 'PEA eligibility stated by the ETF issuer'
        else 'Rule: registered office in the EU/EEA'
    end                                                     as pea_reason,

    l.last_price_date,
    l.last_price_eur,
    nullif(concat_ws(' | ', q.q_close, q.q_close_eur, q.q_close_eur_unit), '') as last_price_eur_quality,

    l.last_price_eur / an.close_1y_ago - 1                  as return_1y_eur,
    nullif(concat_ws(' | ', q.q_close, q.q_close_eur_unit), '') as return_1y_eur_quality,
    l.last_price_eur / an.close_3y_ago - 1                  as return_3y_eur,
    nullif(concat_ws(' | ', q.q_price_history, q.q_close, q.q_close_eur_unit), '') as return_3y_eur_quality,
    r.volatility_1y,
    nullif(concat_ws(' | ', q.q_close, q.q_close_eur_unit), '') as volatility_1y_quality,
    case when fd.first_price_date <= l.last_price_date - interval '3 years'
         then r.max_drawdown_3y_raw end                     as max_drawdown_3y,
    nullif(concat_ws(' | ', q.q_price_history, q.q_close, q.q_close_eur_unit), '') as max_drawdown_3y_quality,

    f.snapshot_date                                         as fundamentals_snapshot_date,
    case when l.fx_currency = 'EUR' then f.market_cap
         else f.market_cap / l.fx_rate end::double precision as market_cap_eur,
    q.q_market_cap                                          as market_cap_eur_quality,
    f.trailing_pe,
    q.q_trailing_pe                                         as trailing_pe_quality,
    f.dividend_yield,
    q.q_dividend_yield                                      as dividend_yield_quality,
    a.expense_ratio,
    q.q_expense_ratio                                       as expense_ratio_quality
from assets a
left join last_price l  using (ticker)
left join first_date fd using (ticker)
left join anchors an    using (ticker)
left join risk r        using (ticker)
left join fundamentals f using (ticker)
left join q             using (ticker)

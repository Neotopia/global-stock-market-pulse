-- Quality source of truth: one row per (ticker, field) that carries a status
-- other than a plain raw value. Kept apart from the marts, which stay unchanged;
-- the display joins on ticker and field, and a value with no row here is
-- 'reported'. When several rules hit the same (ticker, field), the status
-- precedence in macros/quality_status_rank.sql decides (tested by
-- tests/assert_quality_status_precedence.sql). `detail` carries the values a
-- message refers to (FX rate and date for close_eur), null otherwise.
with assets as (
    select ticker, asset_type
    from {{ ref('dim_asset') }}
    where asset_type in ('stock', 'etf')
),

latest_price as (
    select ticker, max(price_date) as last_price_date
    from {{ ref('stg_prices_daily') }}
    group by ticker
),

price_rows as (
    -- every stock / ETF: the history only covers today's index members
    select a.ticker, 'price_history' as field, coalesce(p.last_price_date, current_date) as as_of_date,
           'yfinance' as source, 'reported' as status, 'price_history_survivorship' as message_code
    from assets a
    left join latest_price p using (ticker)

    union all

    -- missing: no price at all for an asset of the universe
    select a.ticker, 'close', current_date, 'yfinance', 'missing', 'close_missing'
    from assets a
    left join latest_price p using (ticker)
    where p.ticker is null

    union all

    -- stale: more than 5 weekdays (trading-day proxy) since the latest price
    select p.ticker, 'close', p.last_price_date, 'yfinance', 'stale', 'close_stale'
    from latest_price p
    join assets a using (ticker)
    where (select count(*)
           from generate_series(p.last_price_date + 1, current_date, interval '1 day') d
           where extract(isodow from d) < 6) > 5
),

latest_fundamentals as (
    select distinct on (ticker) *
    from {{ ref('stg_fundamentals') }}
    order by ticker, snapshot_date desc
),

stock_fundamentals as (
    -- stocks without any snapshot still get their 'missing' rows
    select a.ticker, coalesce(f.snapshot_date, current_date) as as_of_date,
           f.ticker is not null as has_snapshot,
           f.market_cap, f.trailing_pe, f.forward_pe, f.dividend_yield, f.profit_margins,
           f.debt_to_equity_pct, f.return_on_equity, f.yahoo_sector,
           coalesce(f.is_sector_divergent, false) as is_sector_divergent
    from assets a
    left join latest_fundamentals f using (ticker)
    where a.asset_type = 'stock'
),

fundamental_values as (
    select ticker, as_of_date, field, is_null
    from stock_fundamentals
    cross join lateral (values
        ('market_cap',       market_cap is null),
        ('trailing_pe',      trailing_pe is null),
        ('forward_pe',       forward_pe is null),
        ('dividend_yield',   dividend_yield is null),
        ('profit_margins',   profit_margins is null),
        ('debt_to_equity',   debt_to_equity_pct is null),
        ('return_on_equity', return_on_equity is null),
        ('sector',           yahoo_sector is null)
    ) v(field, is_null)
),

fundamental_rows as (
    select ticker, field, as_of_date, 'yfinance' as source, 'missing' as status,
           'fundamental_missing' as message_code
    from fundamental_values
    where is_null

    union all

    select ticker, 'dividend_yield', as_of_date, 'yfinance', 'estimated', 'dividend_yield_estimated'
    from stock_fundamentals
    where dividend_yield is not null

    union all

    select ticker, 'trailing_pe', as_of_date, 'yfinance', 'reported', 'trailing_pe_reported'
    from stock_fundamentals
    where trailing_pe is not null

    union all

    select ticker, 'sector', as_of_date, 'stoxx600_file', 'divergent', 'sector_divergent'
    from stock_fundamentals
    where is_sector_divergent
),

country_rows as (
    select d.ticker, 'legal_country' as field, current_date as as_of_date,
           'gleif' as source, 'divergent' as status, 'legal_country_divergent' as message_code
    from {{ ref('dim_asset') }} d
    where d.asset_type = 'stock' and d.is_country_divergent
),

etf_rows as (
    select ticker, 'expense_ratio' as field, checked_on as as_of_date,
           'etf_kid' as source, 'missing' as status, 'expense_ratio_missing' as message_code
    from {{ ref('stg_etf_pea') }}
    where expense_ratio is null

    union all

    select ticker, 'expense_ratio', checked_on, 'etf_kid', 'stale', 'etf_kid_stale'
    from {{ ref('stg_etf_pea') }}
    where checked_on < current_date - interval '1 year'
),

latest_eur as (
    select distinct on (e.ticker) e.*
    from {{ ref('prices_daily_eur') }} e
    join assets a using (ticker)
    where e.conversion_status in ('converted', 'fx_missing', 'unit_unknown')
    order by e.ticker, e.price_date desc
),

fx_rows as (
    -- the latest EUR value of each non-EUR line: rate used, its source and date, or
    -- why none. ECB and Yahoo more than 1 % apart on that date: 'divergent', both rates.
    select ticker, 'close_eur' as field,
           case when conversion_status = 'converted' then fx_rate_date else price_date end as as_of_date,
           case when fx_source = 'ecb' then 'ecb' else 'yfinance' end as source,
           case
               when conversion_status <> 'converted' then 'missing'
               when fx_is_divergent                  then 'divergent'
               else 'reported'
           end as status,
           case
               when conversion_status = 'fx_missing'   then 'fx_missing'
               when conversion_status = 'unit_unknown' then 'quote_unit_unknown'
               when fx_is_divergent                    then 'fx_divergent'
               when fx_source = 'ecb'                  then 'fx_converted_ecb'
               else 'fx_converted_yahoo'
           end as message_code,
           case conversion_status
               when 'converted' then
                   case when fx_source = 'ecb' then 'ECB reference rate EUR' else 'Yahoo close EUR' end
                   || fx_currency || ' ' || round(fx_rate::numeric, 6)::text
                   || ' (' || fx_currency || ' per 1 EUR) of ' || fx_rate_date::text
                   || ' for price of ' || price_date::text
                   || case when fx_is_divergent
                           then '; Yahoo close ' || round(fx_yahoo_rate::numeric, 6)::text
                                || ' (' || to_char(round(((fx_yahoo_rate / fx_rate - 1) * 100)::numeric, 2), 'SG990.00')
                                || ' % vs ECB)'
                           else '' end
                   || case when unit_divisor <> 1
                           then '; ' || quote_unit || ' divided by ' || unit_divisor::text
                           else '' end
               when 'fx_missing' then 'No EUR' || fx_currency || ' rate within 5 days of ' || price_date::text
               else 'Quote unit ' || coalesce(quote_unit, '?') || ' not in currency_quote_units'
           end as detail
    from latest_eur
),

glitch_rows as (
    -- every GBp day Yahoo published in pounds and prices_daily_eur multiplied by 100
    -- own field, so the latest corrected day sits next to the close_eur row
    select e.ticker, 'close_eur_unit' as field, e.price_date as as_of_date,
           'yfinance' as source, 'estimated' as status,
           'gbp_unit_glitch_fixed' as message_code
    from {{ ref('prices_daily_eur') }} e
    join assets a using (ticker)
    where e.unit_glitch_fixed
),

estr_rows as (
    -- market-wide row: no €STR in the last 7 days means metrics use a 0 % rate
    select 'ESTR' as ticker, 'risk_free_rate' as field, current_date as as_of_date,
           'ecb' as source, 'missing' as status, 'risk_free_rate_missing' as message_code
    where not exists (
        select 1 from {{ ref('stg_estr') }} where rate_date >= current_date - 7
    )
),

manual_rows as (
    select ticker::text, field::text, checked_on::date as as_of_date,
           'manual' as source, 'verified' as status, 'manual_verified' as message_code
    from {{ ref('manual_checks') }}
),

candidates as (
    select *, null::text as detail from price_rows
    union all select *, null from fundamental_rows
    union all select *, null from country_rows
    union all select *, null from etf_rows
    union all select *, null from glitch_rows
    union all select *, null from estr_rows
    union all select *, null from manual_rows
    union all select * from fx_rows
)

select distinct on (ticker, field)
    ticker::text, field::text, as_of_date::date, source::text, status::text, message_code::text,
    detail::text
from candidates
order by ticker, field, {{ quality_status_rank('status') }}, as_of_date desc

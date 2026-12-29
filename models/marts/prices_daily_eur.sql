-- Adjusted daily prices of every dim_asset line, in the listing currency and in EUR.
-- FX: stg_fx_rates = XXX per 1 EUR (ECB reference rate, else Yahoo close; fx_source
-- says which), so price_eur = price_local / rate. The rate of
-- the same date is used, else the last known one up to 5 calendar days back (FX
-- holidays), else null. Quote unit -> currency and divisor come from the
-- currency_quote_units seed (GBp/GBX /100 -> GBP, ZAc /100 -> ZAR, ILA /100 -> ILS...).
-- One listing rule on top: dim_asset says GBP for London lines (iShares) but Yahoo
-- quotes .L stocks in GBp, so GBP + '.L' is read as GBp. A quote unit missing from
-- the seed is left unconverted (unit_unknown). Indices have no currency.
-- Yahoo glitch (seen on ROSE.L): a GBp line published in pounds for a few days, so
-- the price drops by ~100x then comes back. Only for GBp lines, a day priced below
-- 1/50 of the highest of the 10 previous days, and within 0.5x-2x of it once
-- multiplied by 100, is read as pounds and multiplied by 100 (unit_glitch_fixed);
-- data_quality reports each corrected day.
-- Risk-free rate: €STR carried forward up to 7 days (same limit as the
-- data_quality message and the ECB loader), else 0 % with rf_is_fallback.
-- Materialization: VIEW (storage review, 2026-12-04). As a table it took 129 MB
-- (106 MB heap + 23 MB unique index), ~44 % of the 290 MB database on Neon's 512 MB
-- free tier. Options compared on the same data:
--   slim table (per-asset and per-day columns moved to joins, same types so values
--     stay identical): ~30-40 % of the heap saved, but two models and a join view
--     to keep the column list;
--   incremental (merge on ticker+date, last N days rebuilt): saves no space at all,
--     and N must cover the 7-day ECB revision lookback and the 10-row GBp glitch
--     window, so more logic for nothing on storage;
--   view: 129 MB saved, one config line. Cost: a full scan takes ~7 s instead of
--     0.2 s, so each consumer (mart_pea_overview, sem_asset_month, data_quality,
--     tests) pays it once per build (~+1 min on a ~11 min build); a one-ticker query
--     stays < 0.4 s (the ticker filter is pushed under the window). Metabase reads
--     mart_pea_overview, a table, so dashboards do not change.
-- Uniqueness of (ticker, price_date) is now a dbt test instead of a unique index.
{{ config(materialized='view') }}

with assets as (
    select
        ticker,
        asset_type,
        currency,
        case
            when currency = 'GBP' and ticker like '%.L'      then 'GBp'
            else currency
        end                                                 as quote_unit
    from {{ ref('dim_asset') }}
),

raw_prices as (
    select
        p.ticker, p.price_date, p.adj_close, a.asset_type, a.currency, a.quote_unit,
        u.currency                                          as fx_currency,
        u.divisor                                           as unit_divisor
    from {{ ref('stg_prices_daily') }} p
    join assets a on a.ticker = p.ticker
    left join {{ ref('currency_quote_units') }} u on u.quote_unit = a.quote_unit
),

with_ref as (
    select *,
        max(adj_close) over (partition by ticker order by price_date
                             rows between 10 preceding and 1 preceding) as ref_max
    from raw_prices
),

prices as (
    select
        ticker, price_date, asset_type, currency, quote_unit, fx_currency, unit_divisor,
        glitch                                              as unit_glitch_fixed,
        case when glitch then adj_close * 100 else adj_close end as adj_close
    from (
        select *,
            coalesce(quote_unit = 'GBp'
                     and ref_max > 0
                     and adj_close < ref_max / 50
                     and adj_close * 100 between ref_max * 0.5 and ref_max * 2, false) as glitch
        from with_ref
    ) g
),

-- each published rate, valid from its date until the next one, at most 5 days on
fx_valid as (
    select
        currency, rate_date, rate, fx_source, yahoo_rate, is_divergent,
        least(
            coalesce(lead(rate_date) over (partition by currency order by rate_date) - 1,
                     rate_date + 5),
            rate_date + 5
        )                                                   as valid_until
    from {{ ref('stg_fx_rates') }}
),

fx_daily as (
    select f.currency, d::date as day, f.rate, f.rate_date, f.fx_source, f.yahoo_rate,
           f.is_divergent
    from fx_valid f
    cross join lateral generate_series(f.rate_date, f.valid_until, interval '1 day') d
),

estr_valid as (
    select
        rate_date, rate_pct, daily_rate,
        least(coalesce(lead(rate_date) over (order by rate_date) - 1, rate_date + 7),
              rate_date + 7)                                as valid_until
    from {{ ref('stg_estr') }}
),

estr_daily as (
    select d::date as day, e.rate_pct, e.daily_rate
    from estr_valid e
    cross join lateral generate_series(e.rate_date, e.valid_until, interval '1 day') d
)

select
    p.ticker,
    p.price_date,
    p.asset_type,
    p.currency,
    p.quote_unit,
    p.fx_currency,
    p.unit_divisor,
    p.adj_close                                             as adj_close_local,
    p.unit_glitch_fixed,
    case when p.fx_currency = 'EUR' then 1 else fx.rate end as fx_rate,
    case when p.fx_currency = 'EUR' then p.price_date else fx.rate_date end as fx_rate_date,
    case when p.fx_currency = 'EUR' then null else fx.fx_source end as fx_source,
    case when p.fx_currency = 'EUR' then null else fx.yahoo_rate end as fx_yahoo_rate,
    coalesce(p.fx_currency <> 'EUR' and fx.is_divergent, false) as fx_is_divergent,
    case
        when p.fx_currency = 'EUR' then p.adj_close / p.unit_divisor
        else p.adj_close / p.unit_divisor / fx.rate
    end::double precision                                   as adj_close_eur,
    case
        when p.currency is null      then 'not_applicable'
        when p.adj_close is null     then 'no_local_price'
        when p.fx_currency is null   then 'unit_unknown'
        when p.fx_currency = 'EUR'   then 'eur'
        when fx.rate is null         then 'fx_missing'
        else 'converted'
    end                                                     as conversion_status,
    e.rate_pct                                              as estr_rate_pct,
    coalesce(e.daily_rate, 0)                               as rf_daily_rate,
    e.daily_rate is null                                    as rf_is_fallback
from prices p
left join fx_daily fx on fx.currency = p.fx_currency and fx.day = p.price_date
left join estr_daily e on e.day = p.price_date

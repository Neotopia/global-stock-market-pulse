{{ config(severity='warn') }}
-- Warns on tickers missing more than 5 % of weekdays between their first and
-- last price date. Exchange holidays are about 3-4 % of weekdays, hence 5 %.
with coverage as (
    select ticker, min(price_date) as first_day, max(price_date) as last_day, count(*) as days_present
    from {{ ref('stg_prices_daily') }}
    group by ticker
),
expected as (
    select
        c.ticker,
        c.days_present,
        (select count(*)
         from generate_series(c.first_day, c.last_day, interval '1 day') d
         where extract(isodow from d) < 6) as weekdays
    from coverage c
)
select ticker, days_present, weekdays
from expected
where days_present < weekdays * 0.95

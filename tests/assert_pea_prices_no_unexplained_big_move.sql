{{ config(severity='warn') }}
-- Warns on any day where the raw close moves more than 50 % from the previous
-- trading day with no dividend or split recorded for that ticker on that day.
with moves as (
    select
        ticker,
        price_date,
        close,
        lag(close) over (partition by ticker order by price_date) as prev_close
    from {{ ref('stg_prices_daily') }}
)
select m.ticker, m.price_date
from moves m
left join {{ ref('stg_corporate_actions') }} ca
    on ca.ticker = m.ticker and ca.action_date = m.price_date
where m.prev_close > 0
  and abs(m.close / m.prev_close - 1) > 0.50
  and ca.ticker is null

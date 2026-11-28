{{ config(severity='warn') }}
-- Warns on a daily FX move above 10 %: on EUR crosses that is almost always a bad tick.
select currency, rate_date, rate, prev_rate
from (
    select currency, rate_date, rate,
           lag(rate) over (partition by currency order by rate_date) as prev_rate
    from {{ ref('stg_fx_rates') }}
) t
where prev_rate is not null and abs(rate / prev_rate - 1) > 0.10

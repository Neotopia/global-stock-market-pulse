-- One EUR rate per currency and date, rate = units of `currency` per 1 EUR.
-- ECB reference rate when the ECB published one that day (fx_source 'ecb'), else
-- the Yahoo close (fx_source 'yahoo'): currencies outside the ECB list, TARGET2
-- holidays, days the ECB has not published yet. Yahoo stays a cross-check: when
-- both exist and differ by more than 1 %, is_divergent is true. 1 % because the
-- ECB fixing (~14:10 CET) and the Yahoo close are hours apart: EUR crosses move
-- ~0.3-0.6 % a day, so a 1 % gap at the same date is almost always a bad Yahoo
-- tick (EURGBP 2022-10-10: Yahoo 0.979, ECB ~0.877), not market movement.
with ecb as (
    select currency, rate_date, rate from {{ ref('stg_fx_rates_ecb') }}
),

yahoo as (
    select currency, rate_date, rate from {{ ref('stg_fx_rates_yahoo') }}
)

select
    coalesce(e.currency, y.currency)                        as currency,
    coalesce(e.rate_date, y.rate_date)                      as rate_date,
    coalesce(e.rate, y.rate)                                as rate,
    case when e.rate is not null then 'ecb' else 'yahoo' end as fx_source,
    e.rate                                                  as ecb_rate,
    y.rate                                                  as yahoo_rate,
    (y.rate / e.rate - 1)::double precision                 as yahoo_vs_ecb,
    coalesce(abs(y.rate / e.rate - 1) > 0.01, false)        as is_divergent
from ecb e
full outer join yahoo y on y.currency = e.currency and y.rate_date = e.rate_date

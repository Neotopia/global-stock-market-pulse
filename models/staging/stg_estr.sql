-- €STR, one row per ECB publication date (TARGET2 business days).
-- daily_rate uses the money-market convention ACT/360: interest for one calendar day.
select
    date::date                      as rate_date,
    rate_pct::numeric               as rate_pct,
    rate_pct::numeric / 100         as rate_annual,
    rate_pct::numeric / 100 / 360   as daily_rate,
    series_key::text                as series_key
from {{ source('pea_raw', 'estr_daily_raw') }}

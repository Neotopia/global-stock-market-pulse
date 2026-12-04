-- ECB euro reference rates (EXR D.<CUR>.EUR.SP00.A, ingest/ecb_fx.py): one row per
-- currency and TARGET2 business day, rate = units of `currency` per 1 EUR, set
-- around 14:10 CET and published around 16:00 CET (a fixing, not a close).
select
    currency::text   as currency,
    date::date       as rate_date,
    rate::numeric    as rate
from {{ source('pea_raw', 'ecb_fx_daily_raw') }}
where rate > 0

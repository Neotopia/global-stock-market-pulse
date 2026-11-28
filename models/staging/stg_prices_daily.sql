-- Silver layer for PEA daily prices: typed, one row per ticker and trading date.
select
    ticker::text            as ticker,
    date::date              as price_date,
    open::numeric           as open,
    high::numeric           as high,
    low::numeric            as low,
    close::numeric          as close,
    adj_close::numeric      as adj_close,
    volume::bigint          as volume
from {{ source('pea_raw', 'prices_daily_raw') }}

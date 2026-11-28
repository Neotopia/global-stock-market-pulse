-- Dividends and splits, one row per ticker, date and action type.
select
    ticker::text            as ticker,
    date::date              as action_date,
    lower(action_type)      as action_type,
    value::numeric          as action_value
from {{ source('pea_raw', 'corporate_actions_raw') }}

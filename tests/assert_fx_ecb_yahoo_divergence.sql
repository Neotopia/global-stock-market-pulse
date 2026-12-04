{{ config(severity='warn') }}
-- Warns on each currency-day where the ECB reference rate and the Yahoo close
-- differ by more than 1 % (stg_fx_rates.is_divergent). The ECB rate is used; a
-- row here usually means a bad Yahoo tick, sometimes a very volatile day.
select currency, rate_date, ecb_rate, yahoo_rate, yahoo_vs_ecb
from {{ ref('stg_fx_rates') }}
where is_divergent

-- Fails when prices_daily_eur does not have exactly one row per stg_prices_daily
-- row of a dim_asset ticker.
with expected as (
    select count(*) as n
    from {{ ref('stg_prices_daily') }} p
    where p.ticker in (select ticker from {{ ref('dim_asset') }})
),
actual as (
    select count(*) as n from {{ ref('prices_daily_eur') }}
)
select expected.n as expected_rows, actual.n as actual_rows
from expected, actual
where expected.n <> actual.n

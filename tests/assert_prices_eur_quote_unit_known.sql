-- Every priced quote unit (and every quote currency Yahoo reports in the
-- fundamentals) needs a row in the currency_quote_units seed; without it the EUR
-- value is null (unit_unknown). Add the unit with its ISO currency and divisor.
select distinct quote_unit, 'prices_daily_eur' as found_in
from {{ ref('prices_daily_eur') }}
where conversion_status = 'unit_unknown'

union all

select distinct f.currency, 'fundamentals_latest'
from {{ ref('fundamentals_latest') }} f
left join {{ ref('currency_quote_units') }} u on u.quote_unit = f.currency
where f.currency is not null and u.quote_unit is null

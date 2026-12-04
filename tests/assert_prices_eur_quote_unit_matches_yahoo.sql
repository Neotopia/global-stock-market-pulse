-- The EUR conversion trusts the listing currency from the composition file, with
-- one rule on top: a London line in GBP is quoted in pence (GBp). Yahoo states its
-- own quote currency in the fundamentals snapshot; a line where the two resolve to
-- a different currency or divisor (seed currency_quote_units) would be converted
-- with the wrong unit (100x off for pence) without any null or error, so it fails
-- here. Equivalent codes (GBp vs GBX) pass.
select distinct e.ticker, e.quote_unit, f.currency as yahoo_currency
from {{ ref('prices_daily_eur') }} e
join {{ ref('fundamentals_latest') }} f using (ticker)
left join {{ ref('currency_quote_units') }} y on y.quote_unit = f.currency
where e.currency is not null
  and f.currency is not null
  and (y.quote_unit is null
       or y.currency is distinct from e.fx_currency
       or y.divisor is distinct from e.unit_divisor)

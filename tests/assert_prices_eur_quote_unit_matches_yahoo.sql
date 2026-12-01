-- The EUR conversion trusts the listing currency from the composition file, with
-- one rule on top: a London line in GBP is quoted in pence (GBp) and divided by 100.
-- Yahoo states its own quote currency in the fundamentals snapshot; a line where
-- the two disagree would be converted with the wrong unit (100x off for pence)
-- without any null or error, so it fails here.
select distinct e.ticker, e.quote_unit, f.currency as yahoo_currency
from {{ ref('prices_daily_eur') }} e
join {{ ref('fundamentals_latest') }} f using (ticker)
where e.currency is not null
  and f.currency is not null
  and e.quote_unit <> f.currency

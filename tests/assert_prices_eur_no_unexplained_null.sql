-- Fails when a line has a local price and a rate of its currency within the last
-- 5 days, yet no EUR price. Recomputed from staging, independent of the mart joins.
select e.ticker, e.price_date
from {{ ref('prices_daily_eur') }} e
where e.adj_close_eur is null
  and e.adj_close_local is not null
  and e.currency is not null
  and (
      e.quote_unit = 'EUR'
      or exists (
          select 1
          from {{ ref('stg_fx_rates') }} f
          where f.currency = case when e.quote_unit = 'GBp' then 'GBP' else e.quote_unit end
            and f.rate_date between e.price_date - 5 and e.price_date
      )
  )

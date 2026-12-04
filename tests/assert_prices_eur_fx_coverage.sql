-- Every priced day of a non-EUR line needs an EUR rate (same day or carried up to
-- 5 days). Missing days fail, grouped by currency, unless the seed
-- fx_gap_explanations covers them. A currency with no FX series at all (missing
-- from FX_TICKERS in ingest/yahoo_prices.py) shows here with all its days.
select e.fx_currency, count(*) as missing_days, min(e.price_date) as first_day,
       max(e.price_date) as last_day, count(distinct e.ticker) as tickers
from {{ ref('prices_daily_eur') }} e
left join {{ ref('fx_gap_explanations') }} g
    on  g.currency = e.fx_currency
    and e.price_date between g.gap_from and g.gap_to
where e.conversion_status = 'fx_missing'
  and g.currency is null
group by e.fx_currency

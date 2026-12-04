-- Recomputes the 1-year and 3-year EUR returns by hand for three tickers (Paris,
-- London, Frankfurt) and fails when the mart differs by more than 1e-9.
with picked as (
    select ticker from (values ('MC.PA'), ('AZN.L'), ('SAP.DE')) v(ticker)
),
last_p as (
    select distinct on (ticker) ticker, price_date, adj_close_eur
    from {{ ref('prices_daily_eur') }}
    where ticker in (select ticker from picked) and adj_close_eur > 0
    order by ticker, price_date desc
),
manual as (
    select l.ticker,
           l.adj_close_eur / (select p.adj_close_eur from {{ ref('prices_daily_eur') }} p
                              where p.ticker = l.ticker and p.adj_close_eur > 0
                                and p.price_date <= l.price_date - interval '1 year'
                              order by p.price_date desc limit 1) - 1 as r1,
           l.adj_close_eur / (select p.adj_close_eur from {{ ref('prices_daily_eur') }} p
                              where p.ticker = l.ticker and p.adj_close_eur > 0
                                and p.price_date <= l.price_date - interval '3 years'
                              order by p.price_date desc limit 1) - 1 as r3
    from last_p l
)
select m.ticker
from manual m
join {{ ref('mart_pea_overview') }} o using (ticker)
where abs(coalesce(o.return_1y_eur, -999) - coalesce(m.r1, -999)) > 1e-9
   or abs(coalesce(o.return_3y_eur, -999) - coalesce(m.r3, -999)) > 1e-9

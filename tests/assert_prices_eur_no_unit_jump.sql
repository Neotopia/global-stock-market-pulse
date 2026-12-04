-- Signature of a quote-unit bug: an EUR price that moves by a factor near 100 (or
-- 1000) from one priced day to the next, e.g. a pence line read as pounds for a
-- few days. A ratio above 30 or below 1/30 is far outside any real daily move
-- and is reported here; ordinary large moves are covered by
-- assert_pea_prices_no_unexplained_big_move.
select ticker, price_date, prev_price_date, adj_close_eur, prev_eur,
       adj_close_eur / prev_eur as ratio
from (
    select ticker, price_date, adj_close_eur,
           lag(price_date)    over w as prev_price_date,
           lag(adj_close_eur) over w as prev_eur
    from {{ ref('prices_daily_eur') }}
    where adj_close_eur > 0
    window w as (partition by ticker order by price_date)
) t
where prev_eur is not null
  and (adj_close_eur / prev_eur > 30 or adj_close_eur / prev_eur < 1.0 / 30)

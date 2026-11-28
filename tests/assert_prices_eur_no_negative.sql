-- Fails on any negative or zero price, local or EUR, or a non-positive FX rate.
select ticker, price_date, adj_close_local, adj_close_eur, fx_rate
from {{ ref('prices_daily_eur') }}
where adj_close_local <= 0 or adj_close_eur <= 0 or fx_rate <= 0

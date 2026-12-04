-- Fails when mart_pea_overview does not hold exactly the dim_asset stocks and ETFs.
select coalesce(d.ticker, m.ticker) as ticker
from (select ticker from {{ ref('dim_asset') }} where asset_type in ('stock', 'etf')) d
full join {{ ref('mart_pea_overview') }} m using (ticker)
where d.ticker is null or m.ticker is null

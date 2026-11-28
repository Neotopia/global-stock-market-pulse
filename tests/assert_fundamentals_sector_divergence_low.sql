{{ config(severity='warn') }}
-- Warns when more than 15 % of STOXX 600 stocks in the latest snapshot have a
-- Yahoo sector that differs from the composition sector: a few differ by design
-- (GICS vs Morningstar), many would point to a broken mapping.
with latest as (
    select * from {{ ref('stg_fundamentals') }}
    where snapshot_date = (select max(snapshot_date) from {{ ref('stg_fundamentals') }})
      and composition_sector is not null and yahoo_sector is not null
)
select count(*) filter (where is_sector_divergent) as divergent, count(*) as compared
from latest
having count(*) filter (where is_sector_divergent) > 0.15 * count(*)

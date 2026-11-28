-- UK and Swiss securities are not PEA-eligible. pea_eligible does not exist yet
-- (dim_asset, L3c), so this checks etf_pea.pea_eligible_claimed: no ETF claimed
-- eligible may carry a GB/CH ISIN or match a UK/CH composition row.
-- TODO(L3c): rewrite against dim_asset.pea_eligible.
select e.ticker, e.isin, c.country
from {{ ref('stg_etf_pea') }} e
left join {{ ref('stg_stoxx600_composition') }} c
    on c.ticker = e.ticker or c.isin = e.isin
where e.pea_eligible_claimed
  and (left(e.isin, 2) in ('GB', 'CH')
       or c.country in ('United Kingdom', 'Switzerland'))

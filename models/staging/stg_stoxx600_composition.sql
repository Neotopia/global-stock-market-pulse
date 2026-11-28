-- STOXX Europe 600 composition, one row per holding and as_of_date version.
-- isin stays null until the L3a ticker_mapping is joined downstream (dim_asset, L3c).
select
    as_of_date::date        as as_of_date,
    ticker::text            as ticker,
    exchange::text          as exchange,
    isin::text              as isin,
    name::text              as name,
    sector::text            as sector,
    asset_class::text       as asset_class,
    country::text           as country,
    currency::text          as currency,
    market_value::numeric   as market_value,
    weight_pct::numeric     as weight_pct,
    source_fund::text       as source_fund,
    source_file::text       as source_file,
    loaded_at               as loaded_at
from {{ source('pea_raw', 'stoxx600_composition_raw') }}

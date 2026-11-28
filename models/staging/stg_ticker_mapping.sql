-- STOXX 600 ticker mapping from L3a (ingest/), typed. One row per composition key.
select
    as_of_date::date        as as_of_date,
    source_ticker::text     as source_ticker,
    exchange::text          as exchange,
    mic::text               as mic,
    yf_ticker::text         as yf_ticker,
    isin::text              as isin,
    isin_source::text       as isin_source,
    match_method::text      as match_method,
    reference_name::text    as reference_name,
    name_score::numeric     as name_score,
    lei::text               as lei,
    lei_method::text        as lei_method,
    legal_country::text     as legal_country,
    isin_country::text      as isin_country,
    country_flag::text      as country_flag
from {{ source('pea_raw_mapping', 'ticker_mapping') }}

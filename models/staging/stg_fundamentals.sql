-- Weekly Yahoo fundamentals, one row per ticker and snapshot_date, with units cleaned.
-- Later metrics must join the last snapshot on or before the analysed date
-- (snapshot_date <= analysed date), never a later one: no look-ahead.
--
-- Dividend yield rule: depending on the yfinance/Yahoo version, dividendYield
-- arrives as a fraction (0.025) or as a percent (2.5). The unit is uniform within
-- one snapshot, so it is detected per snapshot_date from the median of positive
-- values: real yields are around 1-5 %, so a median above 0.2 means percent and
-- every value of that snapshot is divided by 100. Same rule, unit-tested, in
-- ingest/yahoo_fundamentals.py (detect_dividend_yield_unit). The yield is an
-- estimate from Yahoo, not a computed figure.
--
-- Currency rule: `currency` is Yahoo's QUOTE currency (GBp for London), the unit of
-- the price. Statement amounts (revenue, EBITDA, debt...) are in Yahoo's
-- financialCurrency, which can differ (a London line reporting in USD). No amount
-- here is converted to EUR: market_cap stays as Yahoo gives it and the other
-- fields are ratios. financialCurrency is not ingested yet; any EUR conversion of
-- a statement amount must ingest it and convert with it, never with `currency`.
with raw as (
    -- appended table: keep the latest fetch if a ticker was ever loaded twice the same day
    select distinct on (ticker, snapshot_date) *
    from {{ source('pea_raw_fundamentals', 'fundamentals_snapshot_raw') }}
    order by ticker, snapshot_date, fetched_at desc
),

yield_unit as (
    select
        snapshot_date,
        case
            when percentile_cont(0.5) within group (order by dividend_yield)
                 filter (where dividend_yield > 0) > 0.2 then 'percent'
            else 'fraction'
        end as dividend_yield_unit
    from raw
    group by snapshot_date
),

composition as (
    -- STOXX 600 sector (iShares, GICS names) from the latest composition, per Yahoo ticker
    select distinct on (m.yf_ticker) m.yf_ticker as ticker, c.sector
    from {{ ref('stg_stoxx600_composition') }} c
    join {{ ref('stg_ticker_mapping') }} m
        on  m.as_of_date    = c.as_of_date
        and m.source_ticker = c.ticker
        and m.exchange      = c.exchange
    where m.yf_ticker is not null
      and c.as_of_date = (select max(as_of_date) from {{ ref('stg_stoxx600_composition') }})
    order by m.yf_ticker, c.weight_pct desc nulls last
),

cleaned as (
    select
        r.ticker::text                                  as ticker,
        r.snapshot_date::date                           as snapshot_date,
        r.market_cap::numeric                           as market_cap,
        r.trailing_pe::numeric                          as trailing_pe,
        r.forward_pe::numeric                           as forward_pe,
        r.dividend_yield::numeric                       as dividend_yield_raw,
        u.dividend_yield_unit,
        case when u.dividend_yield_unit = 'percent'
             then r.dividend_yield::numeric / 100
             else r.dividend_yield::numeric end         as dividend_yield,
        r.profit_margins::numeric                       as profit_margins,
        -- Yahoo gives debt/equity in percent (80 = 0.8x); kept as is, see yml
        r.debt_to_equity::numeric                       as debt_to_equity_pct,
        r.return_on_equity::numeric                     as return_on_equity,
        r.sector::text                                  as yahoo_sector,
        -- Yahoo (Morningstar) sector names mapped onto the GICS names used by iShares
        case r.sector
            when 'Basic Materials'        then 'Materials'
            when 'Communication Services' then 'Communication'
            when 'Consumer Cyclical'      then 'Consumer Discretionary'
            when 'Consumer Defensive'     then 'Consumer Staples'
            when 'Financial Services'     then 'Financials'
            when 'Healthcare'             then 'Health Care'
            when 'Technology'             then 'Information Technology'
            else r.sector
        end::text                                       as yahoo_sector_gics,
        -- Yahoo (Morningstar) industry, e.g. 'Aerospace & Defense'; no composition equivalent
        r.industry::text                                as yahoo_industry,
        c.sector::text                                  as composition_sector,
        r.country::text                                 as yahoo_country,
        r.currency::text                                as currency,
        r.quote_type::text                              as quote_type,
        r.source_version::text                          as source_version,
        r.fetched_at                                    as fetched_at
    from raw r
    join yield_unit u using (snapshot_date)
    left join composition c using (ticker)
)

select
    *,
    -- true when both sectors are known and differ after mapping. The two
    -- classifications are not identical (GICS vs Morningstar), so a flag is a
    -- prompt to look, not an error.
    coalesce(composition_sector is not null and yahoo_sector_gics is not null
             and composition_sector <> yahoo_sector_gics, false) as is_sector_divergent
from cleaned

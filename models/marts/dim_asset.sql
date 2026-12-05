-- One row per Yahoo ticker: indices, STOXX 600 stocks (latest composition) and PEA ETFs,
-- with the PEA eligibility flag and where it comes from. Descriptive only, never advice.
with composition as (
    select *
    from {{ ref('stg_stoxx600_composition') }}
    where as_of_date = (select max(as_of_date) from {{ ref('stg_stoxx600_composition') }})
),

overrides as (
    select isin, pea_eligible::boolean as pea_eligible
    from {{ ref('pea_overrides') }}
),

stocks as (
    select
        m.yf_ticker                                         as ticker,
        coalesce(c.isin, m.isin)                            as isin,
        c.name,
        'stock'                                             as asset_type,
        c.sector,
        f.yahoo_industry                                    as industry,
        c.country,
        m.legal_country,
        m.isin_country,
        m.country_flag,
        c.currency,
        c.exchange,
        m.mic,
        null::numeric                                       as expense_ratio,
        coalesce(m.legal_country, m.isin_country,
                 {{ country_name_to_iso2('c.country') }})   as pea_country,
        null::boolean                                       as etf_claim
    from composition c
    join {{ ref('stg_ticker_mapping') }} m
        on  m.as_of_date    = c.as_of_date
        and m.source_ticker = c.ticker
        and m.exchange      = c.exchange
    left join {{ ref('fundamentals_latest') }} f on f.ticker = m.yf_ticker
    where m.yf_ticker is not null
),

etfs as (
    select
        ticker, isin, name, 'etf' as asset_type, null as sector, null as industry, null as country,
        null as legal_country, left(isin, 2) as isin_country, null as country_flag,
        currency,
        case when ticker like '%.PA' then 'Euronext Paris'
             when ticker like '%.DE' then 'Xetra' end       as exchange,
        case when ticker like '%.PA' then 'XPAR'
             when ticker like '%.DE' then 'XETR' end        as mic,
        expense_ratio, null as pea_country, pea_eligible_claimed as etf_claim
    from {{ ref('stg_etf_pea') }}
),

indices as (
    select
        ticker, null as isin, name, 'index' as asset_type, null as sector, null as industry, null as country,
        null as legal_country, null as isin_country, null as country_flag,
        null as currency, null as exchange, null as mic, null::numeric as expense_ratio,
        null as pea_country, null::boolean as etf_claim
    from {{ ref('tickers') }}
    where type = 'index'
),

assets as (
    select * from stocks
    union all select * from etfs
    union all select * from indices
)

select
    a.ticker, a.isin, a.name, a.asset_type, a.sector, a.industry, a.country, a.legal_country,
    a.isin_country,
    a.country_flag = 'divergent'                            as is_country_divergent,
    a.currency, a.exchange, a.mic, a.expense_ratio,
    case
        when a.asset_type = 'index' then false
        when o.isin is not null     then o.pea_eligible
        when a.asset_type = 'etf'   then coalesce(a.etf_claim, false)
        else coalesce({{ is_pea_eligible('a.pea_country') }}, false)
    end                                                     as pea_eligible,
    case
        when a.asset_type = 'index' then 'rule'
        when o.isin is not null     then 'override'
        when a.asset_type = 'etf'   then 'etf_claim'
        else 'rule'
    end                                                     as pea_rule_source
from assets a
left join overrides o on o.isin = a.isin

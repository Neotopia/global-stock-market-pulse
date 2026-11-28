-- Hand-curated PEA ETF list from the etf_pea seed, typed for downstream joins.
select
    ticker,
    isin,
    name,
    benchmark,
    expense_ratio::numeric      as expense_ratio,
    nullif(distribution, '')    as distribution,
    nullif(replication, '')     as replication,
    issuer,
    currency,
    checked_on::date            as checked_on,
    source_url,
    pea_eligible_claimed::boolean as pea_eligible_claimed
from {{ ref('etf_pea') }}

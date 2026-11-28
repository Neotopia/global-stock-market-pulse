-- Last known fundamentals per ticker: the most recent snapshot. snapshot_date is
-- kept so a reader sees how old the values are. For history-aware metrics use
-- stg_fundamentals with snapshot_date <= the analysed date instead (no look-ahead).
select distinct on (ticker)
    *,
    current_date - snapshot_date as snapshot_age_days
from {{ ref('stg_fundamentals') }}
order by ticker, snapshot_date desc

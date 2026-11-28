{{ config(severity='warn') }}
-- Warns on any ETF row whose source page was last read more than 365 days ago,
-- so stale fees or eligibility claims get re-checked by hand.
select ticker, checked_on
from {{ ref('stg_etf_pea') }}
where checked_on is null
   or checked_on < current_date - interval '365 days'

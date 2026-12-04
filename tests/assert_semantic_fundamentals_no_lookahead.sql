-- Look-ahead bias guard for the semantic layer: every fundamentals value used at a
-- date must come from the last snapshot on or before that date. Fails on a row that
-- uses a later snapshot, or an older snapshot when a newer one (still <= the date)
-- existed, or no snapshot although one existed.
with expected as (
    select m.ticker, m.metric_date,
           (select max(s.snapshot_date) from {{ ref('stg_fundamentals') }} s
             where s.ticker = m.ticker and s.snapshot_date <= m.metric_date) as expected_snapshot
    from {{ ref('sem_fundamentals_asof') }} m
)

select f.ticker, f.metric_date, f.snapshot_date, e.expected_snapshot
from {{ ref('sem_fundamentals_asof') }} f
join expected e using (ticker, metric_date)
where f.snapshot_date > f.metric_date
   or f.snapshot_date is distinct from e.expected_snapshot

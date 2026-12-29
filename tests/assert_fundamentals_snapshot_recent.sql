{{ config(severity='warn') }}
-- Warns when the latest fundamentals snapshot is more than 8 days old: the
-- snapshot is taken once 6+ days old, so a missed one shows up here.
select max(snapshot_date) as last_snapshot
from {{ ref('stg_fundamentals') }}
having max(snapshot_date) < current_date - 8

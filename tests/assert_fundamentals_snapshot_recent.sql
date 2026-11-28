{{ config(severity='warn') }}
-- Warns when the latest fundamentals snapshot is more than 8 days old: the
-- snapshot runs every Monday, so one missed week shows up here.
select max(snapshot_date) as last_snapshot
from {{ ref('stg_fundamentals') }}
having max(snapshot_date) < current_date - 8

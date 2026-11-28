-- Fails when a composition version does not hold 590-610 rows: the index has
-- 600 members and the iShares fund holds a few more or less around reviews.
select as_of_date, count(*) as n_rows
from {{ ref('stg_stoxx600_composition') }}
group by as_of_date
having count(*) not between 590 and 610

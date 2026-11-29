-- Fixed-input check of the data_quality status precedence: for one
-- (ticker, field) hit by several rules, the winner must be the first status
-- of verified > divergent > missing > stale > estimated > reported present.
with candidates(case_id, status) as (
    values
        (1, 'reported'), (1, 'estimated'), (1, 'stale'), (1, 'missing'), (1, 'divergent'), (1, 'verified'),
        (2, 'reported'), (2, 'estimated'), (2, 'stale'), (2, 'missing'), (2, 'divergent'),
        (3, 'reported'), (3, 'estimated'), (3, 'stale'), (3, 'missing'),
        (4, 'reported'), (4, 'estimated'), (4, 'stale'),
        (5, 'reported'), (5, 'estimated'),
        (6, 'reported'),
        (7, 'estimated'), (7, 'verified')
),
expected(case_id, status) as (
    values (1, 'verified'), (2, 'divergent'), (3, 'missing'), (4, 'stale'),
           (5, 'estimated'), (6, 'reported'), (7, 'verified')
),
winner as (
    select distinct on (case_id) case_id, status
    from candidates
    order by case_id, {{ quality_status_rank('status') }}
)
select e.case_id, e.status as expected_status, w.status as actual_status
from expected e
left join winner w using (case_id)
where w.status is distinct from e.status

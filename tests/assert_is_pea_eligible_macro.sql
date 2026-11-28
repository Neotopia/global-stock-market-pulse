-- Fixed inputs for the is_pea_eligible macro; returns the rows where it disagrees.
with cases (country_code, taxed, expected) as (
    values
        ('FR', true,  true),
        ('DE', null,  true),
        ('NO', true,  true),
        ('IS', true,  true),
        ('GB', true,  false),
        ('CH', true,  false),
        ('JE', true,  false),
        ('US', true,  false),
        ('FR', false, false),
        (null, true,  null)
)
select *
from cases
where {{ is_pea_eligible('country_code', 'taxed') }} is distinct from expected

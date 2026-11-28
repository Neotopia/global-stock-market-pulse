-- UK and Swiss securities are not PEA-eligible. No eligible row may carry a GB/CH
-- legal country (or ISIN prefix when GLEIF has none). A GB/CH composition country is
-- allowed only through a hand-checked pea_overrides row (e.g. TUI AG, DCC plc).
select ticker, legal_country, isin_country, country, pea_rule_source
from {{ ref('dim_asset') }}
where pea_eligible
  and (legal_country in ('GB', 'CH')
       or (legal_country is null and isin_country in ('GB', 'CH'))
       or (country in ('United Kingdom', 'Switzerland') and pea_rule_source <> 'override'))

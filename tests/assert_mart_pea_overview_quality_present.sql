-- Fails when data_quality has a row for a shown value but the mart's quality
-- column for that value is empty.
with expected as (
    select ticker, field from {{ ref('data_quality') }}
    where field in ('close', 'close_eur', 'price_history', 'market_cap', 'trailing_pe',
                    'dividend_yield', 'expense_ratio', 'sector', 'legal_country')
)
select e.ticker, e.field
from expected e
join {{ ref('mart_pea_overview') }} m using (ticker)
where case e.field
          when 'close'          then m.last_price_eur_quality
          when 'close_eur'      then m.last_price_eur_quality
          when 'price_history'  then m.return_3y_eur_quality
          when 'market_cap'     then m.market_cap_eur_quality
          when 'trailing_pe'    then m.trailing_pe_quality
          when 'dividend_yield' then m.dividend_yield_quality
          when 'expense_ratio'  then m.expense_ratio_quality
          when 'sector'         then m.sector_quality
          when 'legal_country'  then m.legal_country_quality
      end is null

-- How complete the data is, so a metric is only exposed on enough data.
--   scope = 'price_history': per ticker, share of expected trading days present
--           over the last 1, 3 and 5 years (expected = weekdays; exchange holidays
--           are about 3-4 % of weekdays, which the threshold absorbs).
--   scope = 'fundamentals' : per fundamentals field, share of stocks with a value
--           in their latest snapshot (subject = field name, window_years null).
-- Completeness threshold: below 90 % (completeness_threshold) a metric built on
-- this data must not be exposed; is_complete_enough carries that decision.
{% set completeness_threshold = 0.9 %}

with window_end as (
    select max(price_date) as end_date from {{ ref('stg_prices_daily') }}
),

assets as (
    select ticker from {{ ref('dim_asset') }} where asset_type in ('stock', 'etf')
),

windows as (
    select w.years, (e.end_date - make_interval(years => w.years))::date + 1 as start_date, e.end_date
    from window_end e
    cross join (values (1), (3), (5)) w(years)
),

expected as (
    select years, start_date, end_date,
           (select count(*) from generate_series(start_date, end_date, interval '1 day') d
            where extract(isodow from d) < 6) as expected_days
    from windows
),

price_completeness as (
    select
        'price_history'::text                            as scope,
        a.ticker::text                                   as subject,
        x.years                                          as window_years,
        x.expected_days::bigint                          as expected_count,
        count(p.price_date)::bigint                      as present_count
    from assets a
    cross join expected x
    left join {{ ref('stg_prices_daily') }} p
        on  p.ticker = a.ticker
        and p.price_date between x.start_date and x.end_date
        and extract(isodow from p.price_date) < 6
    group by a.ticker, x.years, x.expected_days
),

latest_fundamentals as (
    select a.ticker, f.*
    from {{ ref('dim_asset') }} a
    left join lateral (
        select * from {{ ref('stg_fundamentals') }} s
        where s.ticker = a.ticker order by s.snapshot_date desc limit 1
    ) f on true
    where a.asset_type = 'stock'
),

fundamentals_completeness as (
    select
        'fundamentals'::text   as scope,
        v.field::text          as subject,
        null::int              as window_years,
        count(*)::bigint       as expected_count,
        count(*) filter (where v.has_value)::bigint as present_count
    from latest_fundamentals f
    cross join lateral (values
        ('market_cap',       f.market_cap is not null),
        ('trailing_pe',      f.trailing_pe is not null),
        ('forward_pe',       f.forward_pe is not null),
        ('dividend_yield',   f.dividend_yield is not null),
        ('profit_margins',   f.profit_margins is not null),
        ('debt_to_equity',   f.debt_to_equity_pct is not null),
        ('return_on_equity', f.return_on_equity is not null),
        ('sector',           f.yahoo_sector is not null)
    ) v(field, has_value)
    group by v.field
),

unioned as (
    select * from price_completeness
    union all select * from fundamentals_completeness
)

select
    scope, subject, window_years, expected_count, present_count,
    round(least(present_count::numeric / nullif(expected_count, 0), 1), 4) as completeness,
    {{ completeness_threshold }}::numeric                                  as completeness_threshold,
    coalesce(present_count::numeric / nullif(expected_count, 0) >= {{ completeness_threshold }}, false)
                                                                           as is_complete_enough
from unioned

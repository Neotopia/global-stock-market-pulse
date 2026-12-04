-- Semantic layer base: one row per asset (stock or ETF) and month-end date, with
-- the trailing window metrics exposed to MetricFlow as simple measures.
--
-- Why a dbt model: MetricFlow cannot express path-dependent window metrics
-- (drawdown, rolling volatility, Sharpe/Sortino over a trailing window) natively;
-- they are computed here and MetricFlow only selects them.
--
-- Grain: metric_date = last EUR price date of each calendar month per ticker (the
-- current month uses the latest price). Returns are MONTHLY (default frequency):
-- r_m = close_m / close_{m-1} - 1 on adj_close_eur. A window of N years (1, 3, 5)
-- uses the 12N monthly returns ending at metric_date and is null unless all 12N
-- consecutive months are present.
--   return_ann_Ny   (close / close N years of months earlier)^(365.25 / days) - 1
--   volatility_ann  stddev_samp(r_m) * sqrt(12)
--   max_drawdown    min(close_k / running max - 1) over the N+1 years of month-end
--                   closes in the window (monthly, so it understates intra-month falls)
--   sharpe          mean(r_m - rf_m) * 12 / volatility_ann; rf = €STR or 0
--   sortino         mean(r_m - rf_m) * 12 / (sqrt(mean(min(r_m - rf_m, 0)^2)) * sqrt(12))
--   calmar          return_ann / |max_drawdown|
-- rf_m: €STR interest accrued between the two month-end dates (rf_daily_rate x
-- calendar days, simple interest), from prices_daily_eur.
-- Liquidity: avg_traded_value_eur_1m = mean over the month of adj_close_eur x volume
-- (adjusted close, so an approximation of the traded value).
-- expense_ratio: ETF value from dim_asset, current only (not historised).
{{ config(materialized='table',
          indexes=[{'columns': ['ticker', 'metric_date'], 'unique': true}]) }}

with daily as (
    select
        p.ticker, p.price_date, p.adj_close_eur::float8 as close_eur,
        p.rf_daily_rate::float8 as rf_daily_rate,
        coalesce(p.price_date - lag(p.price_date) over (partition by p.ticker order by p.price_date), 0) as gap_days,
        p.adj_close_eur::float8 * s.volume as traded_value_eur
    from {{ ref('prices_daily_eur') }} p
    join {{ ref('dim_asset') }} a on a.ticker = p.ticker and a.asset_type in ('stock', 'etf')
    left join {{ ref('stg_prices_daily') }} s on s.ticker = p.ticker and s.price_date = p.price_date
    where p.adj_close_eur > 0
),

months as (
    select
        ticker,
        date_trunc('month', price_date)::date               as month_start,
        max(price_date)                                     as metric_date,
        sum(rf_daily_rate * gap_days)                       as rf_month,
        avg(traded_value_eur)                               as avg_traded_value_eur_1m
    from daily
    group by 1, 2
),

monthly as (
    select
        m.*, d.close_eur,
        case when lag(m.month_start) over w = (m.month_start - interval '1 month')::date
             then d.close_eur / lag(d.close_eur) over w - 1 end as ret
    from months m
    join daily d on d.ticker = m.ticker and d.price_date = m.metric_date
    window w as (partition by m.ticker order by m.month_start)
),

windows as (
    select unnest(array[1, 3, 5]) as yrs
),

members as (
    -- each anchor month x window x month in [anchor - N years, anchor]
    select
        a.ticker, a.metric_date, w.yrs, a.close_eur as anchor_close, k.month_start,
        k.close_eur, k.ret, k.rf_month,
        k.month_start > (a.month_start - make_interval(years => w.yrs))::date as in_returns,
        k.close_eur / max(k.close_eur) over (
            partition by a.ticker, a.metric_date, w.yrs order by k.month_start
            rows between unbounded preceding and current row) - 1 as drawdown
    from monthly a
    cross join windows w
    join monthly k
      on k.ticker = a.ticker
     and k.month_start between (a.month_start - make_interval(years => w.yrs))::date and a.month_start
),

stats as (
    select
        m.ticker, m.metric_date, m.yrs,
        count(m.ret) filter (where in_returns)                                     as n_returns,
        stddev_samp(m.ret) filter (where in_returns) * sqrt(12)                    as vol,
        avg(m.ret - m.rf_month) filter (where in_returns) * 12                     as mean_excess_estr,
        avg(m.ret) filter (where in_returns) * 12                                  as mean_excess_zero,
        sqrt(avg(power(least(m.ret - m.rf_month, 0), 2)) filter (where in_returns)) * sqrt(12) as downside_estr,
        sqrt(avg(power(least(m.ret, 0), 2)) filter (where in_returns)) * sqrt(12)  as downside_zero,
        min(m.drawdown)                                                            as max_dd
    from members m
    group by 1, 2, 3
),

start_close as (
    select a.ticker, a.metric_date, w.yrs, s.close_eur as start_close, s.metric_date as start_date,
           a.close_eur as end_close
    from monthly a
    cross join windows w
    join monthly s
      on s.ticker = a.ticker
     and s.month_start = (a.month_start - make_interval(years => w.yrs))::date
),

per_window as (
    select
        st.ticker, st.metric_date, st.yrs,
        power(sc.end_close / sc.start_close, 365.25 / (st.metric_date - sc.start_date)) - 1 as ret_ann,
        st.vol,
        st.max_dd,
        case when st.vol > 0 then st.mean_excess_estr / st.vol end               as sharpe_estr,
        case when st.vol > 0 then st.mean_excess_zero / st.vol end               as sharpe_zero,
        case when st.downside_estr > 0 then st.mean_excess_estr / st.downside_estr end as sortino_estr,
        case when st.downside_zero > 0 then st.mean_excess_zero / st.downside_zero end as sortino_zero
    from stats st
    join start_close sc using (ticker, metric_date, yrs)
    where st.n_returns = 12 * st.yrs
),

p as (
    select
        ticker, metric_date,
        {% for y in [1, 3, 5] %}
        max(ret_ann)      filter (where yrs = {{ y }}) as return_ann_{{ y }}y,
        max(vol)          filter (where yrs = {{ y }}) as volatility_ann_{{ y }}y,
        max(max_dd)       filter (where yrs = {{ y }}) as max_drawdown_{{ y }}y,
        max(sharpe_estr)  filter (where yrs = {{ y }}) as sharpe_{{ y }}y,
        max(sharpe_zero)  filter (where yrs = {{ y }}) as sharpe_{{ y }}y_rf0,
        max(sortino_estr) filter (where yrs = {{ y }}) as sortino_{{ y }}y,
        max(sortino_zero) filter (where yrs = {{ y }}) as sortino_{{ y }}y_rf0,
        max(case when max_dd < 0 then ret_ann / abs(max_dd) end)
                          filter (where yrs = {{ y }}) as calmar_{{ y }}y{{ "," if not loop.last }}
        {% endfor %}
    from per_window
    group by 1, 2
)

select
    m.ticker,
    m.metric_date,
    m.ticker || '|' || m.metric_date                       as asset_month_id,
    m.close_eur,
    m.ret                                                  as return_1m,
    m.avg_traded_value_eur_1m,
    a.expense_ratio::float8                                as expense_ratio,
    {% for y in [1, 3, 5] %}
    p.return_ann_{{ y }}y, p.volatility_ann_{{ y }}y, p.max_drawdown_{{ y }}y,
    p.sharpe_{{ y }}y, p.sharpe_{{ y }}y_rf0, p.sortino_{{ y }}y, p.sortino_{{ y }}y_rf0,
    p.calmar_{{ y }}y{{ "," if not loop.last }}
    {% endfor %}
from monthly m
join {{ ref('dim_asset') }} a on a.ticker = m.ticker
left join p on p.ticker = m.ticker and p.metric_date = m.metric_date

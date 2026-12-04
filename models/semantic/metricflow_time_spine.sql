-- Daily time spine required by MetricFlow (dbt docs: one row per day, column
-- date_day). Covers the price history (from 2021) with margin; ~2.5k rows.
{{ config(materialized='table') }}

select d::date as date_day
from generate_series('2020-01-01'::date, '2027-12-31'::date, interval '1 day') as d

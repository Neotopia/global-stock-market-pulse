-- Spike F2: daily time spine required by MetricFlow.
{{ config(materialized='table') }}

SELECT day::date AS date_day
FROM generate_series('2000-01-01'::date, '2030-12-31'::date, interval '1 day') AS day

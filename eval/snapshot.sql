-- Frozen, dated copy of the tables the expected answers are computed from.
-- Run ONLY through `python -m eval.snapshot --create --yes`, with the author's go-ahead:
-- it creates a schema and tables on Neon (about 11 MB, see eval/README.md).
-- :snapshot_date is replaced by the script (ISO date of the snapshot).

create schema eval_snapshot;

create table eval_snapshot.sem_asset_month as select * from public.sem_asset_month;
create table eval_snapshot.sem_fundamentals_asof as select * from public.sem_fundamentals_asof;
create table eval_snapshot.dim_asset as select * from public.dim_asset;

create table eval_snapshot.snapshot_meta as
select
    date ':snapshot_date'                         as snapshot_date,
    (select max(metric_date) from public.sem_asset_month) as max_metric_date,
    now()                                          as created_at;

create index on eval_snapshot.sem_asset_month (metric_date, ticker);
create index on eval_snapshot.sem_fundamentals_asof (metric_date, ticker);

comment on schema eval_snapshot is
    'L6b agent evaluation: frozen copy, never refreshed in place. Drop and recreate to move the date.';

# Operations scripts

## `check_limits.py`: free-tier usage after each refresh

Run as the last step of `refresh-data.yml`. Writes a table to the job summary
and raises annotations; thresholds live in the constants block at the top.

| Check | Warning | Fails the run |
|---|---|---|
| Neon storage (`pg_database_size`, 0.5 GB free tier) | 70 % | 90 % |
| Run duration (from `JOB_STARTED_AT` or `--duration-minutes`) | > 20 min | never |
| Neon compute hours (needs `NEON_API_KEY` + `NEON_PROJECT_ID`) | 70 % | never |

The compute-hours check is skipped with a notice while the two Neon secrets
are absent. Output never contains the connection string, hostname or rows.

Locally: `python scripts/ops/check_limits.py` (reads `DATABASE_URL` from `.env`).

## `readonly_role.sql`: the read-only role

One role, `pulse_readonly`, for everything that only reads (Metabase, agent,
MCP server, demo). It gets `SELECT` on `public`, `public_staging` and
`pea_raw`, now and for future tables; nothing else. The script is idempotent.

The author applies it, once, and again whenever a schema is added:

1. Run the script as the owner role (the one in `DATABASE_URL`, which creates
   the tables), so the default privileges cover future tables:
   `psql "$DATABASE_URL" -f scripts/ops/readonly_role.sql`
2. Allow login and set a password (kept out of the repo and of shell history),
   in the Neon console or with `\password pulse_readonly` in `psql`, then
   `ALTER ROLE pulse_readonly LOGIN;`.
3. Store the read-only connection string only where a reader needs it
   (Metabase settings, a local `.env`), never in the repo.
4. Check: connected as `pulse_readonly`, a `SELECT` works and
   `CREATE TABLE public.t (x int);` fails with "permission denied".

A new private schema needs no action: it stays invisible to this role.

Known limit: the role can still create temporary tables, because Postgres
grants `TEMPORARY` on the database to `PUBLIC` by default and the script's
revoke on the role alone does not remove it. Temporary tables last one
connection, are visible only to it and touch no project data. Revoking
`TEMPORARY` from `PUBLIC` would also affect the dbt role, which may need
temporary tables for incremental models, so it is left as is (author's
choice, 2026-12-04).

Neon refuses `\password` (it sends a hashed password); set it with
`ALTER ROLE pulse_readonly WITH LOGIN PASSWORD '...';` after
`\set HISTCONTROL ignorespace` and a leading space, so the line stays out of
the psql history.

## `check_freshness.py`: is a source late?

Run by `data-check.yml` after each refresh, and on Wednesday and Friday at
12:00 UTC. Compares the last date stored for each source with what the last
refresh should have loaded; limits are the constants at the top.

A late source opens one issue, "Data refresh: a source is late" (source names
and dates only), closed by itself once the data is back. The Wednesday and
Friday checks also relaunch a refresh.

Locally: `python scripts/ops/check_freshness.py` (reads `DATABASE_URL` from `.env`).

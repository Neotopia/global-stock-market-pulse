"""Create the frozen eval_snapshot schema, or estimate its size.

    python -m eval.snapshot              # size estimate only (read-only, default)
    python -m eval.snapshot --print-sql  # show the SQL that --create would run
    python -m eval.snapshot --create --yes   # CREATES a schema on Neon: author's go-ahead only

The estimate reads pg_total_relation_size of the source tables with
READONLY_DATABASE_URL. Creating needs DATABASE_URL (a role that may create schemas).
Connection strings come from the environment or the repo's .env and are never printed.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SQL_FILE = Path(__file__).resolve().parent / "snapshot.sql"
SOURCE_TABLES = ["sem_asset_month", "sem_fundamentals_asof", "dim_asset"]


def _env(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    for env_file in (ROOT / ".env", ROOT.parents[2] / ".env" if len(ROOT.parents) > 2 else None):
        if env_file and env_file.exists():
            for line in env_file.read_text().splitlines():
                if line.startswith(f"{name}="):
                    return line.split("=", 1)[1].strip().strip("'\"")
    return None


def render_sql(snapshot_date: str) -> str:
    date.fromisoformat(snapshot_date)  # validate before substituting
    return SQL_FILE.read_text(encoding="utf-8").replace(":snapshot_date", snapshot_date)


def estimate_bytes(conn) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(
            "select c.relname, pg_total_relation_size(c.oid) from pg_class c "
            "join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relname = any(%s)",
            (SOURCE_TABLES,),
        )
        return dict(cur.fetchall())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="eval_snapshot: estimate (default) or create")
    p.add_argument("--print-sql", action="store_true")
    p.add_argument("--create", action="store_true", help="create the schema (needs --yes)")
    p.add_argument("--yes", action="store_true", help="confirm the author agreed to create it")
    p.add_argument("--date", default=date.today().isoformat())
    args = p.parse_args(argv)

    if args.print_sql:
        print(render_sql(args.date))
        return 0

    import psycopg2

    if args.create:
        if not args.yes:
            print("Refusing to create eval_snapshot without --yes (author's go-ahead).", file=sys.stderr)
            return 2
        url = _env("DATABASE_URL")
        if not url:
            print("DATABASE_URL is not set.", file=sys.stderr)
            return 2
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(render_sql(args.date))
        print(f"eval_snapshot created (snapshot_date {args.date}).")
        return 0

    url = _env("READONLY_DATABASE_URL")
    if not url:
        print("READONLY_DATABASE_URL is not set.", file=sys.stderr)
        return 2
    conn = psycopg2.connect(url)
    try:
        conn.set_session(readonly=True)
        sizes = estimate_bytes(conn)
    finally:
        conn.close()
    total = sum(sizes.values())
    for name in SOURCE_TABLES:
        print(f"  {name:24s} {sizes.get(name, 0) / 1e6:7.2f} MB")
    print(f"  {'total (with indexes)':24s} {total / 1e6:7.2f} MB  + snapshot_meta (<0.1 MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

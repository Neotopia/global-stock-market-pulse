"""Database access for the MCP server, always through the read-only role.

Numbers come from MetricFlow (Python API, same engine as `mf query`). Two fixed,
parameterised lookups read `dim_asset`/`etf_pea` and `data_quality` for the
profile and quality tools. There is no free-form SQL entry point.

The connection string is READONLY_DATABASE_URL; it is split into MCP_PG_*
environment variables read by mcp_server/dbt_profile/profiles.yml and never
logged.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import decimal
import functools
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

from mcp_server.sanitize import register_secret

ROOT = Path(__file__).resolve().parents[1]
PROFILE_DIR = Path(__file__).resolve().parent / "dbt_profile"
MANIFEST = ROOT / "target" / "semantic_manifest.json"


class ConfigError(RuntimeError):
    """READONLY_DATABASE_URL is missing or unusable."""


class DatabaseUnavailable(RuntimeError):
    """Any connection, driver or engine failure. The original text (which can name the
    host) stays out of the message, the tool result and the log."""

    MESSAGE = "Database unavailable: the query could not run. Try again later; no details are shown."

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


def _guarded(fn):
    """Replace any failure of a database call with DatabaseUnavailable (no chained text)."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DatabaseUnavailable:
            raise
        except Exception:
            raise DatabaseUnavailable() from None

    return wrapper


def readonly_url() -> str:
    url = os.environ.get("READONLY_DATABASE_URL")
    if not url:
        with contextlib.suppress(ImportError):
            from dotenv import dotenv_values

            for env_file in (ROOT / ".env", ROOT.parents[2] / ".env"):  # worktree: main checkout
                if env_file.exists():
                    url = dotenv_values(env_file).get("READONLY_DATABASE_URL")
                    if url:
                        break
    if not url:
        raise ConfigError("READONLY_DATABASE_URL is not set.")
    p = urlparse(url)
    register_secret(url, p.hostname, p.username, p.password, p.path.lstrip("/"))
    return url


def export_profile_env(url: str) -> None:
    """Split the URL into the MCP_PG_* variables the dbt profile reads."""
    p = urlparse(url)
    register_secret(url, p.hostname, p.username, p.password, p.path.lstrip("/"))
    if p.scheme not in ("postgres", "postgresql") or not p.hostname:
        raise ConfigError("READONLY_DATABASE_URL is not a postgres URL.")
    os.environ.update(
        MCP_PG_HOST=p.hostname,
        MCP_PG_PORT=str(p.port or 5432),
        MCP_PG_USER=unquote(p.username or ""),
        MCP_PG_PASSWORD=unquote(p.password or ""),
        MCP_PG_DBNAME=p.path.lstrip("/") or "postgres",
    )


def _plain(value):
    """JSON-safe scalar: Decimal -> float, dates -> ISO string."""
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


class Backend:
    """Lazy MetricFlow engine plus the two fixed lookups."""

    def __init__(self) -> None:
        self._engine = None
        self._url: str | None = None

    # ── connection ──────────────────────────────────────────────────────
    def _conn(self):
        import psycopg2

        if self._url is None:
            self._url = readonly_url()
        conn = psycopg2.connect(self._url)
        conn.set_session(readonly=True, autocommit=True)
        return conn

    def _fetch(self, sql: str, params: dict) -> list[dict]:
        import psycopg2.extras

        with contextlib.closing(self._conn()) as conn:
            cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
            cur.execute(sql, params)
            return [{k: _plain(v) for k, v in row.items()} for row in cur.fetchall()]

    # ── MetricFlow ──────────────────────────────────────────────────────
    def engine(self):
        if self._engine is not None:
            return self._engine
        url = readonly_url()
        export_profile_env(url)
        # stdout carries the MCP protocol: dbt's own output goes to stderr.
        with contextlib.redirect_stdout(sys.stderr):
            if not MANIFEST.exists():
                dbt = Path(sys.executable).parent / "dbt"
                subprocess.run(
                    [str(dbt), "parse", "--quiet", "--profiles-dir", str(PROFILE_DIR)],
                    cwd=ROOT, check=True, stdout=sys.stderr, stderr=sys.stderr,
                )
            from dbt_metricflow.cli.dbt_connectors.adapter_backed_client import AdapterBackedSqlClient
            from dbt_metricflow.cli.dbt_connectors.dbt_config_accessor import dbtArtifacts, dbtProjectMetadata
            from metricflow.engine.metricflow_engine import MetricFlowEngine
            from metricflow_semantics.model.semantic_manifest_lookup import SemanticManifestLookup

            meta = dbtProjectMetadata.load_from_paths(profiles_path=PROFILE_DIR, project_path=ROOT)
            artifacts = dbtArtifacts.load_from_project_metadata(meta)
            self._engine = MetricFlowEngine(
                semantic_manifest_lookup=SemanticManifestLookup(artifacts.semantic_manifest),
                sql_client=AdapterBackedSqlClient(artifacts.adapter),
            )
        return self._engine

    @_guarded
    def query(self, metrics, group_by, where, order_by, limit) -> list[dict]:
        from metricflow.engine.metricflow_engine import MetricFlowQueryRequest

        request = MetricFlowQueryRequest.create(
            metric_names=list(metrics),
            group_by_names=list(group_by) or None,
            where_constraints=list(where) or None,
            order_by_names=list(order_by) or None,
            limit=limit,
        )
        with contextlib.redirect_stdout(sys.stderr):
            result = self.engine().query(request)
        table = result.result_df
        if table is None:
            return []
        cols = list(table.column_names)
        return [{c: _plain(v) for c, v in zip(cols, row)} for row in table.rows]

    def recent_metric_dates(self, before: str) -> list[str]:
        """Latest metric date strictly before `before` (YYYY-MM-DD), as a list of 0 or 1.

        The cutoff is in the query: a month in progress can hold any number of dates."""
        where = ["{{ TimeDimension('metric_time', 'day') }} < '" + dt.date.fromisoformat(before).isoformat() + "'"]
        rows = self.query(["return_ann_1y"], ["metric_time__day"], where, ["-metric_time__day"], 1)
        return [r["metric_time__day"][:10] for r in rows]

    @_guarded
    def asset_names(self) -> list[dict]:
        """Tickers and names of the universe, to suggest close matches."""
        return self._fetch("select ticker, name from public.dim_asset order by ticker", {})

    @_guarded
    def industry_values(self) -> list[str]:
        """Distinct industries of the universe, to match what the user typed."""
        rows = self._fetch("select distinct industry from public.dim_asset where industry is not null order by 1", {})
        return [r["industry"] for r in rows]

    # ── fixed lookups ───────────────────────────────────────────────────
    @_guarded
    def asset_profile(self, ticker: str) -> dict | None:
        rows = self._fetch(
            """
            select a.ticker, a.isin, a.name, a.asset_type, a.sector, a.industry, a.country,
                   a.legal_country, a.currency, a.exchange, a.pea_eligible, a.pea_rule_source,
                   e.benchmark, e.distribution, e.replication, e.issuer,
                   e.checked_on as etf_document_checked_on
            from public.dim_asset a
            left join public.etf_pea e on e.ticker = a.ticker
            where upper(a.ticker) = upper(%(t)s)
            """,
            {"t": ticker},
        )
        return rows[0] if rows else None

    @_guarded
    def data_quality(self, ticker: str, field: str | None) -> list[dict]:
        return self._fetch(
            """
            select q.ticker, q.field, q.status, q.as_of_date, q.source, q.message_code,
                   m.message, q.detail
            from public.data_quality q
            left join public.data_quality_messages m using (message_code)
            where upper(q.ticker) = upper(%(t)s)
              and (%(f)s::text is null or q.field = %(f)s)
            order by q.field
            """,
            {"t": ticker, "f": field},
        )

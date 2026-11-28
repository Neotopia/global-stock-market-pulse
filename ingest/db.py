"""Neon/PostgreSQL helpers for the Bronze layer."""
from __future__ import annotations

from os import environ

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine


def make_engine(url: str | None = None) -> Engine:
    """Build an engine from DATABASE_URL, forcing psycopg2 (newer SQLAlchemy defaults to psycopg3)."""
    url = url if url is not None else environ["DATABASE_URL"]
    return create_engine(url.replace("postgresql://", "postgresql+psycopg2://", 1))


def replace_table(df: pd.DataFrame, table: str, engine: Engine, cascade: bool) -> None:
    """Drop the table (optionally CASCADE, to drop dependent dbt views), then reload it."""
    with engine.begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS {table}{' CASCADE' if cascade else ''}"))
    df.to_sql(table, engine, if_exists="replace", index=False)


def load_to_postgres(df: pd.DataFrame, engine: Engine) -> None:
    """Drop and reload stock_prices_raw. CASCADE drops dependent dbt views; dbt run recreates them."""
    replace_table(df, "stock_prices_raw", engine, cascade=True)

"""Static checks on scripts/ops/readonly_role.sql: it must only ever grant reads."""

import re
from pathlib import Path

SQL = (Path(__file__).resolve().parents[2] / "scripts" / "ops" / "readonly_role.sql").read_text()
CODE = re.sub(r"--[^\n]*", "", SQL).upper()
GRANTS = re.findall(r"\bGRANT\b(.*?)\bTO\b", CODE, flags=re.S)
ALLOWED_SCHEMAS = {"PUBLIC", "PUBLIC_STAGING", "PEA_RAW"}


def test_has_grants():
    assert GRANTS


def test_only_read_privileges_granted():
    for g in GRANTS:
        for word in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER", "ALL PRIVILEGES"):
            assert word not in g, g
        assert not re.search(r"\bCREATE\b", g), g


def test_no_superuser_or_dangerous_statements():
    assert not re.search(r"(?<!NO)SUPERUSER", CODE)
    assert not re.search(r"(?<!NO)CREATEROLE|(?<!NO)CREATEDB|(?<!NO)BYPASSRLS", CODE)
    assert "PASSWORD" not in CODE
    for stmt in ("DROP ", "DELETE FROM", "TRUNCATE ", "INSERT INTO", "UPDATE "):
        assert stmt not in CODE, stmt


def test_idempotent_role_creation():
    assert "IF NOT EXISTS (SELECT 1 FROM PG_ROLES" in CODE


def test_only_known_schemas():
    schemas = set()
    for m in re.findall(r"IN SCHEMA ([\w, ]+?) (?:GRANT|TO)", CODE):
        schemas |= {s.strip() for s in m.split(",")}
    for m in re.findall(r"ON SCHEMA ([\w, ]+?) (?:TO|FROM)", CODE):
        schemas |= {s.strip() for s in m.split(",")}
    assert schemas == ALLOWED_SCHEMAS

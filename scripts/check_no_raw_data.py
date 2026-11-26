"""Pre-commit guard: block raw data files from reaching the public repo.

Fails when a staged file is under data/ or private/ (even if force-added),
is a spreadsheet or columnar data file, or is larger than MAX_BYTES.
Seeds stay allowed: they are small, curated and reviewed by hand.
"""
from __future__ import annotations

import sys
from pathlib import Path

BLOCKED_DIRS = ("data/", "private/")
BLOCKED_SUFFIXES = {".xlsx", ".xls", ".parquet", ".feather", ".pkl", ".db", ".sqlite"}
MAX_BYTES = 500_000


def main(paths: list[str]) -> int:
    errors: list[str] = []
    for raw in paths:
        path = Path(raw)
        posix = path.as_posix()
        if posix.startswith(BLOCKED_DIRS):
            errors.append(f"{posix}: files under data/ or private/ are never committed")
        elif path.suffix.lower() in BLOCKED_SUFFIXES:
            errors.append(f"{posix}: raw data format {path.suffix} is not committed")
        elif path.is_file() and path.stat().st_size > MAX_BYTES:
            errors.append(f"{posix}: {path.stat().st_size} bytes exceeds {MAX_BYTES}")
    for error in errors:
        print(error)
    if errors:
        print("See docs/data_governance.md (raw third-party data stays out of git).")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""STOXX Europe 600 composition from a hand-downloaded iShares holdings file (spec S4).

No automated download: the iShares terms of use were not found, so the author saves
the "all holdings" export of the iShares STOXX Europe 600 UCITS ETF (DE)
(EXSA, DE0002635307) by hand each quarter into data/stoxx600/ (git-ignored):

  data/stoxx600/EXSA_holdings_YYYY-MM-DD.csv     (.xlsx also accepted)

ISIN and sector from this file take priority over yfinance downstream. Every
quarterly version is kept: rows are merged on (as_of_date, isin) into
stoxx600_composition_raw, so loading the same file twice changes nothing and a new
as_of_date adds a new version without touching older ones.

  python3 -m ingest.stoxx600 [PATH] [--dry-run]
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "stoxx600"
TABLE = "stoxx600_composition_raw"
DATASET = "pea_raw"
PIPELINE_NAME = "stoxx600"
SOURCE_FUND = "EXSA"  # iShares STOXX Europe 600 UCITS ETF (DE), DE0002635307

MIN_ROWS, MAX_ROWS = 550, 650
WEIGHT_TOLERANCE = 2.0  # percentage points around 100 %; cash/derivatives are dropped

# Header aliases (English and German iShares exports) → normalised column name.
COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "ticker": ("ticker", "emittententicker", "issuer ticker"),
    "name": ("name",),
    "sector": ("sector", "sektor"),
    "asset_class": ("asset class", "anlageklasse"),
    "market_value": ("market value", "marktwert"),
    "weight_pct": ("weight (%)", "gewichtung (%)", "weight"),
    "isin": ("isin",),
    "country": ("location", "standort", "country", "land"),
    "exchange": ("exchange", "börse", "boerse"),
    "currency": ("currency", "market currency", "marktwährung", "währung"),
}
REQUIRED = ("ticker", "name", "sector", "asset_class", "weight_pct", "isin", "country")
EQUITY_CLASSES = {"equity", "aktien"}

# iShares sector labels (GICS-based), English and German.
KNOWN_SECTORS = {
    "Communication", "Communication Services", "Consumer Discretionary", "Consumer Staples",
    "Energy", "Financials", "Health Care", "Industrials", "Information Technology",
    "Materials", "Real Estate", "Utilities",
    "Kommunikation", "Zyklische Konsumgüter", "Nichtzyklische Konsumgüter", "Energie",
    "Financials", "Gesundheitsversorgung", "Industrie", "IT", "Materialien", "Immobilien",
    "Versorger",
}

AS_OF_LABEL = re.compile(r"^\s*(fund )?(holdings as of|positionen per|stand)\b", re.I)
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_GERMAN_MONTHS = {"jan": "Jan", "feb": "Feb", "mär": "Mar", "mrz": "Mar", "apr": "Apr",
                  "mai": "May", "jun": "Jun", "jul": "Jul", "aug": "Aug", "sep": "Sep",
                  "okt": "Oct", "nov": "Nov", "dez": "Dec"}


class CompositionError(ValueError):
    """A blocking validation issue: the file is not loaded."""


@dataclass(frozen=True)
class Issue:
    blocking: bool
    message: str

    def __str__(self) -> str:
        return f"[{'BLOCKING' if self.blocking else 'warning'}] {self.message}"


# ── Reading ───────────────────────────────────────────────────────────────────

def newest_file(directory: Path = DATA_DIR) -> Path:
    """Most recently modified .csv/.xlsx/.xls file in directory."""
    files = [p for p in directory.glob("*") if p.suffix.lower() in {".csv", ".xlsx", ".xls"}]
    if not files:
        raise FileNotFoundError(f"no holdings file in {directory} (expected .csv or .xlsx)")
    return max(files, key=lambda p: p.stat().st_mtime)


def read_rows(path: Path) -> list[list[str]]:
    """Every row of the file as strings, preamble included."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        text = path.read_bytes().decode("utf-8-sig", errors="replace")
        delimiter = ";" if text.count(";") > text.count(",") else ","
        return [row for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    if suffix in {".xlsx", ".xls"}:
        head = path.read_bytes()[:64].lstrip()
        if head.startswith(b"<"):
            raise CompositionError(
                f"{path.name} is an XML/HTML spreadsheet (iShares' .xls export); "
                "open it and save as .csv or .xlsx, or download the CSV instead")
        engine = "openpyxl" if suffix == ".xlsx" else None
        frame = pd.read_excel(path, header=None, dtype=str, engine=engine)
        return [["" if pd.isna(v) else str(v) for v in row] for row in frame.itertuples(index=False)]
    raise CompositionError(f"unsupported file type {suffix} (use .csv or .xlsx)")


def _norm(cell: str) -> str:
    return re.sub(r"\s+", " ", cell.replace("\xa0", " ")).strip().lower()


def find_header(rows: list[list[str]]) -> int:
    """Index of the table header: the first row with both a ticker and an ISIN column."""
    for i, row in enumerate(rows):
        cells = {_norm(c) for c in row}
        if cells & set(COLUMN_ALIASES["ticker"]) and "isin" in cells:
            return i
    raise CompositionError("no header row with Ticker and ISIN columns found")


def parse_date(text: str) -> date:
    """Holdings date as written by iShares: 'Nov 27, 2026', '27.Nov.2026', '27/11/2026'…"""
    s = text.strip().strip('"').replace("\xa0", " ")
    for de, en in _GERMAN_MONTHS.items():
        s = re.sub(rf"\b{de}\w*", en, s, flags=re.IGNORECASE)
    for fmt in ("%b %d, %Y", "%d.%b.%Y", "%d. %b %Y", "%d %b %Y", "%d/%m/%Y", "%d.%m.%Y",
                "%Y-%m-%d", "%B %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise CompositionError(f"unreadable holdings date: {text!r}")


def extract_as_of(preamble: list[list[str]]) -> date:
    """as_of_date from the preamble line 'Fund Holdings as of,<date>' (or German 'Positionen per')."""
    for row in preamble:
        cells = [c for c in row if c.strip()]
        if len(cells) >= 2 and AS_OF_LABEL.search(cells[0]):
            return parse_date(cells[1])
    raise CompositionError("no 'Fund Holdings as of' line in the preamble")


def parse_number(text: str) -> float | None:
    """'1,234.56', '1.234,56', '2.31', '-' → float or None."""
    s = str(text).strip().replace("\xa0", "").replace(" ", "").replace("%", "")
    if s in {"", "-", "--", "nan"}:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if re.fullmatch(r"-?\d+,\d{1,4}", s) else s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_holdings(path: Path) -> tuple[date, pd.DataFrame]:
    """(as_of_date, equity rows with normalised columns) from one holdings file."""
    rows = read_rows(path)
    h = find_header(rows)
    as_of = extract_as_of(rows[:h])
    header = [_norm(c) for c in rows[h]]
    mapping: dict[int, str] = {}
    for idx, cell in enumerate(header):
        for name, aliases in COLUMN_ALIASES.items():
            if cell in aliases and name not in mapping.values():
                mapping[idx] = name
    missing = [c for c in REQUIRED if c not in mapping.values()]
    if missing:
        raise CompositionError(f"missing columns: {', '.join(missing)}")

    records = []
    for row in rows[h + 1:]:
        if not any(c.strip() for c in row) or len(row) < len(mapping):
            continue  # blank lines and the legal footer after the table
        records.append({name: (row[i].strip() if i < len(row) else "") for i, name in mapping.items()})
    df = pd.DataFrame(records)
    for col in COLUMN_ALIASES:
        if col not in df.columns:
            df[col] = ""
    df = df[df["asset_class"].str.strip().str.lower().isin(EQUITY_CLASSES)].copy()
    df["isin"] = df["isin"].str.upper().str.replace(" ", "", regex=False)
    df["weight_pct"] = df["weight_pct"].map(parse_number)
    df["market_value"] = df["market_value"].map(parse_number)
    df = df[list(COLUMN_ALIASES)].reset_index(drop=True)
    return as_of, df


# ── Validation (pure) ─────────────────────────────────────────────────────────

def isin_checksum_ok(isin: str) -> bool:
    """ISO 6166 check digit (Luhn on letters expanded to two digits)."""
    if not ISIN_RE.match(isin):
        return False
    digits = "".join(str(int(ch, 36)) for ch in isin[:-1])
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            n = n - 9 if n > 9 else n
        total += n
    return (10 - total % 10) % 10 == int(isin[-1])


def validate(df: pd.DataFrame, min_rows: int = MIN_ROWS, max_rows: int = MAX_ROWS,
             weight_tolerance: float = WEIGHT_TOLERANCE) -> list[Issue]:
    """All issues found in the equity rows; blocking ones stop the load."""
    issues: list[Issue] = []
    n = len(df)
    if not min_rows <= n <= max_rows:
        issues.append(Issue(True, f"{n} equity rows, expected {min_rows}–{max_rows}"))

    bad = [i for i in df["isin"] if not isin_checksum_ok(str(i))]
    if bad:
        issues.append(Issue(True, f"{len(bad)} invalid ISIN(s): {', '.join(map(str, bad[:10]))}"))
    dupes = sorted(df.loc[df["isin"].duplicated(keep=False), "isin"].unique())
    if dupes:
        issues.append(Issue(True, f"duplicate ISIN(s): {', '.join(dupes[:10])}"))

    weights = df["weight_pct"]
    if weights.isna().any():
        issues.append(Issue(True, f"{int(weights.isna().sum())} row(s) without a weight"))
    total = float(weights.sum(skipna=True))
    if abs(total - 100.0) > weight_tolerance:
        issues.append(Issue(True, f"weights sum to {total:.2f} %, expected 100 ± {weight_tolerance}"))
    elif abs(total - 100.0) > 0.5:
        issues.append(Issue(False, f"weights sum to {total:.2f} %"))

    unknown = sorted(set(df["sector"]) - KNOWN_SECTORS)
    if unknown:
        issues.append(Issue(False, f"unknown sector label(s): {', '.join(map(str, unknown))}"))
    empty_country = int((df["country"].str.strip() == "").sum())
    if empty_country:
        issues.append(Issue(True, f"{empty_country} row(s) with an empty country"))
    return issues


def check(df: pd.DataFrame, **kwargs) -> list[Issue]:
    """validate(), logging warnings and raising CompositionError on blocking issues."""
    issues = validate(df, **kwargs)
    for issue in issues:
        logger.warning("%s", issue)
    blocking = [i for i in issues if i.blocking]
    if blocking:
        raise CompositionError("; ".join(i.message for i in blocking))
    return issues


# ── Loading ───────────────────────────────────────────────────────────────────

def to_records(as_of: date, df: pd.DataFrame, source_file: str) -> list[dict]:
    loaded_at = datetime.now().astimezone()
    out = df.assign(as_of_date=as_of, source_fund=SOURCE_FUND, source_file=source_file,
                    loaded_at=loaded_at)
    out = out.astype(object).where(out.notna(), None)
    return out.to_dict("records")


def make_pipeline(destination=None, pipelines_dir=None, pipeline_name: str = PIPELINE_NAME):
    import dlt

    from ingest.yahoo_prices import make_destination

    return dlt.pipeline(pipeline_name=pipeline_name,
                        destination=destination if destination is not None else make_destination(),
                        dataset_name=DATASET, pipelines_dir=pipelines_dir)


def load(records: list[dict], pipeline):
    """Merge on (as_of_date, isin): one version per as_of_date, reloads are idempotent."""
    import dlt

    resource = dlt.resource(records, name=TABLE, write_disposition="merge",
                            primary_key=("as_of_date", "isin"),
                            columns={"as_of_date": {"data_type": "date"},
                                     "weight_pct": {"data_type": "double"},
                                     "market_value": {"data_type": "double"}})
    return pipeline.run(resource)


def run(path: Path | None = None, pipeline=None, dry_run: bool = False,
        **validate_kwargs) -> tuple[date, pd.DataFrame, list[Issue]]:
    path = Path(path) if path else newest_file()
    as_of, df = parse_holdings(path)
    issues = check(df, **validate_kwargs)
    logger.info("%s: %d equity rows as of %s", path.name, len(df), as_of)
    if not dry_run:
        info = load(to_records(as_of, df, path.name), pipeline or make_pipeline())
        logger.info("%s", info)
    return as_of, df, issues


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load a STOXX Europe 600 holdings file.")
    parser.add_argument("path", nargs="?", type=Path,
                        help=f"holdings file (default: newest file in {DATA_DIR})")
    parser.add_argument("--dry-run", action="store_true", help="parse and validate only")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s — %(message)s")
    try:
        as_of, df, issues = run(args.path, dry_run=args.dry_run)
    except (CompositionError, FileNotFoundError) as exc:
        logger.error("%s", exc)
        return 1
    print(f"as_of_date={as_of} rows={len(df)} warnings={len(issues)}"
          f"{' (dry run, nothing loaded)' if args.dry_run else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

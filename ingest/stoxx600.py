"""STOXX Europe 600 composition from a hand-downloaded iShares holdings file (spec S4).

No automated download: the iShares terms of use were not found, so the author saves
the "all holdings" export of the iShares STOXX Europe 600 UCITS ETF (DE)
(EXSA, DE0002635307; any STOXX Europe 600 share class works) by hand each quarter
into data/stoxx600/ (git-ignored):

  data/stoxx600/STT6_holdings_YYYY-MM-DD.csv     (or EXSA_…; .xlsx also accepted)

Sector and country from this file take priority over yfinance downstream. The
export has no ISIN column: isin stays null here and is filled by the mapping lot
(L3a). Identity key is (as_of_date, ticker, exchange). Every quarterly version is
kept: rows are merged on that key into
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
# Equity weights as a share of the whole fund (cash and derivatives excluded).
MIN_WEIGHT, MAX_WEIGHT = 95.0, 101.0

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
REQUIRED = ("ticker", "name", "sector", "asset_class", "weight_pct", "country", "exchange")
EQUITY_CLASSES = {"equity", "aktien"}

# iShares sector labels (GICS-based, English export).
KNOWN_SECTORS = {
    "Communication", "Communication Services", "Consumer Discretionary", "Consumer Staples",
    "Energy", "Financials", "Health Care", "Industrials", "Information Technology",
    "Materials", "Real Estate", "Utilities",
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
    """Index of the table header: the first row with a ticker and an asset class column."""
    for i, row in enumerate(rows):
        cells = {_norm(c) for c in row}
        if cells & set(COLUMN_ALIASES["ticker"]) and cells & set(COLUMN_ALIASES["asset_class"]):
            return i
    raise CompositionError("no header row with Ticker and Asset Class columns found")


def parse_date(text: str) -> date:
    """Holdings date as written by iShares: '26/Nov/2026', 'Nov 27, 2026', '27/11/2026'…"""
    s = text.strip().strip('"').replace("\xa0", " ")
    for de, en in _GERMAN_MONTHS.items():
        s = re.sub(rf"\b{de}\w*", en, s, flags=re.IGNORECASE)
    for fmt in ("%b %d, %Y", "%d/%b/%Y", "%d.%b.%Y", "%d. %b %Y", "%d %b %Y", "%d/%m/%Y", "%d.%m.%Y",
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
    df["isin"] = df["isin"].str.upper().str.replace(" ", "", regex=False).replace("", None)
    df["weight_pct"] = df["weight_pct"].map(parse_number)
    df["market_value"] = df["market_value"].map(parse_number)
    df = df[list(COLUMN_ALIASES)].reset_index(drop=True)
    return as_of, tidy(df)


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """Two clean-ups seen in the real export, counted in df.attrs for validate():
    a security split over several identical lines (only value and weight differ) is
    summed into one row; a zero-weight row without a ticker is dropped."""
    blank = df["ticker"].fillna("").str.strip().isin({"", "-"})
    zero = blank & (df["weight_pct"].fillna(0) == 0)
    df = df[~zero]
    keys = [c for c in df.columns if c not in ("market_value", "weight_pct")]
    before = len(df)
    df = (df.fillna({"isin": ""})
          .groupby(keys, sort=False, as_index=False)[["market_value", "weight_pct"]]
          .sum(min_count=1)[list(COLUMN_ALIASES)])
    df["isin"] = df["isin"].replace("", None)
    df.attrs = {"dropped_blank_zero": int(zero.sum()), "merged_lines": before - len(df)}
    return df.reset_index(drop=True)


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
             min_weight: float = MIN_WEIGHT, max_weight: float = MAX_WEIGHT) -> list[Issue]:
    """All issues found in the equity rows; blocking ones stop the load."""
    issues: list[Issue] = []
    n = len(df)
    if not min_rows <= n <= max_rows:
        issues.append(Issue(True, f"{n} equity rows, expected {min_rows}–{max_rows}"))

    isins = df["isin"].dropna()
    bad = [i for i in isins if not isin_checksum_ok(str(i))]
    if bad:
        issues.append(Issue(True, f"{len(bad)} invalid ISIN(s): {', '.join(map(str, bad[:10]))}"))
    key = df[["ticker", "exchange"]]
    dupes = sorted(key[key.duplicated(keep=False)].drop_duplicates()
                   .apply(lambda r: f"{r.ticker}@{r.exchange}", axis=1))
    if dupes:
        issues.append(Issue(True, f"duplicate (ticker, exchange): {', '.join(dupes[:10])}"))

    weights = df["weight_pct"]
    if weights.isna().any():
        issues.append(Issue(True, f"{int(weights.isna().sum())} row(s) without a weight"))
    total = float(weights.sum(skipna=True))
    if not min_weight <= total <= max_weight:
        issues.append(Issue(True, f"equity weights sum to {total:.2f} %, "
                                  f"expected {min_weight}–{max_weight}"))

    if df.attrs.get("merged_lines"):
        issues.append(Issue(False, f"{df.attrs['merged_lines']} split line(s) merged into "
                                   "one row per security"))
    if df.attrs.get("dropped_blank_zero"):
        issues.append(Issue(False, f"{df.attrs['dropped_blank_zero']} zero-weight row(s) "
                                   "without a ticker dropped"))
    unknown = sorted(set(df["sector"]) - KNOWN_SECTORS)
    if unknown:
        issues.append(Issue(False, f"unknown sector label(s): {', '.join(map(str, unknown))}"))
    for col, label in (("country", "Location"), ("exchange", "Exchange"), ("ticker", "Ticker")):
        empty = int((df[col].fillna("").str.strip().isin({"", "-"})).sum())
        if empty:
            issues.append(Issue(True, f"{empty} row(s) with an empty {label}"))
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
    """Merge on (as_of_date, ticker, exchange): one version per as_of_date, reloads idempotent."""
    import dlt

    resource = dlt.resource(records, name=TABLE, write_disposition="merge",
                            primary_key=("as_of_date", "ticker", "exchange"),
                            columns={"as_of_date": {"data_type": "date"},
                                     "isin": {"data_type": "text", "nullable": True},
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
    from dotenv import load_dotenv  # DATABASE_URL from the git-ignored .env, as load_data.py does
    load_dotenv()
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

"""Legal head-office country from GLEIF (spec S5b; CC0 data, gate G7 cleared 2026-11-28).

Two GLEIF sources, both cached under the git-ignored data/gleif/ and never committed:

1. the ISIN→LEI mapping file (one zip per publication, ~ a few million lines),
   read as a stream and reduced to the ISINs we need (isin_lei_subset.csv);
2. LEI records from the public API, fetched in batches for those LEIs only
   (lei_records.json), giving the legal address country.

The ISIN prefix is the issuing country, not always the head office: a mismatch is
kept and flagged `divergent` for data_quality, never "corrected".
"""
from __future__ import annotations

import csv
import io
import json
import logging
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "gleif"
MAPPING_LATEST_URL = "https://mapping.gleif.org/api/v2/isin-lei/latest"
LEI_RECORDS_URL = "https://api.gleif.org/api/v1/lei-records"
LEI_BATCH = 100          # LEIs per API call (filter[lei] accepts a comma list)
REQUESTS_PER_MINUTE = 50  # GLEIF asks for at most 60

# ISIN prefixes that are not ISO 3166 countries (international / supranational).
NON_COUNTRY_PREFIXES = {"XS", "EU", "XC", "XA", "XB", "XD", "XF", "QS", "QT"}


# ── Pure parsing ──────────────────────────────────────────────────────────────

def isin_country(isin: str | None) -> str | None:
    """Two-letter ISIN prefix when it is a country code, else None."""
    if not isin or len(isin) < 2:
        return None
    prefix = isin[:2].upper()
    return None if prefix in NON_COUNTRY_PREFIXES else prefix


def country_flag(isin_cc: str | None, legal_cc: str | None) -> str:
    """'match', 'divergent' (flagged for data_quality) or 'unknown' (a side is missing)."""
    if not isin_cc or not legal_cc:
        return "unknown"
    return "match" if isin_cc.upper() == legal_cc.upper() else "divergent"


def filter_mapping(lines: Iterable[str], wanted: set[str]) -> dict[str, str]:
    """{ISIN: LEI} from the mapping CSV (header 'LEI,ISIN'), kept only for wanted ISINs."""
    reader = csv.reader(lines)
    header = [h.strip().upper() for h in next(reader, [])]
    try:
        lei_i, isin_i = header.index("LEI"), header.index("ISIN")
    except ValueError as exc:
        raise ValueError(f"unexpected GLEIF mapping header: {header}") from exc
    out: dict[str, str] = {}
    for row in reader:
        if len(row) > max(lei_i, isin_i) and row[isin_i] in wanted:
            out[row[isin_i]] = row[lei_i]
    return out


def parse_lei_records(payload: dict) -> dict[str, dict]:
    """{LEI: {legal_country, hq_country, legal_name, status}} from one API page."""
    out = {}
    for rec in payload.get("data", []):
        entity = rec.get("attributes", {}).get("entity", {})
        out[rec["id"]] = {
            "legal_country": (entity.get("legalAddress") or {}).get("country"),
            "hq_country": (entity.get("headquartersAddress") or {}).get("country"),
            "legal_name": (entity.get("legalName") or {}).get("name"),
            "status": entity.get("status"),
        }
    return out


def chunks(items: list[str], size: int) -> Iterator[list[str]]:
    for i in range(0, len(items), size):
        yield items[i:i + size]


# ── Network + cache ───────────────────────────────────────────────────────────

def _session():
    import requests

    s = requests.Session()
    s.headers["User-Agent"] = "global-stock-market-pulse (personal research)"
    return s


def mapping_file(data_dir: Path = DATA_DIR, session=None) -> Path:
    """Latest ISIN→LEI zip, downloaded once per GLEIF publication."""
    session = session or _session()
    meta = session.get(MAPPING_LATEST_URL, timeout=30).json()["data"]["attributes"]
    path = data_dir / meta["fileName"]
    if path.exists():
        return path
    data_dir.mkdir(parents=True, exist_ok=True)
    logger.info("downloading GLEIF mapping %s", meta["fileName"])
    tmp = path.with_suffix(".part")
    with session.get(meta["downloadLink"], stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with tmp.open("wb") as fh:
            for block in resp.iter_content(1 << 20):
                fh.write(block)
    tmp.rename(path)
    return path


def isin_to_lei(isins: set[str], data_dir: Path = DATA_DIR, session=None) -> dict[str, str]:
    """{ISIN: LEI} for the given ISINs, from the cached subset when it covers them."""
    subset = data_dir / "isin_lei_subset.csv"
    cached: dict[str, str] = {}
    seen: set[str] = set()
    if subset.exists():
        with subset.open() as fh:
            for row in csv.DictReader(fh):
                seen.add(row["isin"])
                if row["lei"]:
                    cached[row["isin"]] = row["lei"]
    if isins <= seen:
        return {i: cached[i] for i in isins if i in cached}
    path = mapping_file(data_dir, session)
    with zipfile.ZipFile(path) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        with zf.open(name) as raw:
            found = filter_mapping(io.TextIOWrapper(raw, encoding="utf-8-sig"), isins | seen)
    with subset.open("w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["isin", "lei"])
        for isin in sorted(isins | seen):
            writer.writerow([isin, found.get(isin, "")])
    return {i: found[i] for i in isins if i in found}


def lei_records(leis: set[str], data_dir: Path = DATA_DIR, session=None) -> dict[str, dict]:
    """LEI records for the given LEIs; only the ones missing from the cache are fetched."""
    from ingest.batching import RateLimiter

    cache_path = data_dir / "lei_records.json"
    cache: dict[str, dict] = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    missing = sorted(leis - cache.keys())
    if missing:
        session = session or _session()
        limiter = RateLimiter(REQUESTS_PER_MINUTE)
        for batch in chunks(missing, LEI_BATCH):
            limiter.acquire()
            resp = session.get(LEI_RECORDS_URL, timeout=60, params={
                "filter[lei]": ",".join(batch), "page[size]": len(batch)})
            resp.raise_for_status()
            cache.update(parse_lei_records(resp.json()))
        data_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=0, sort_keys=True))
    return {lei: cache[lei] for lei in leis if lei in cache}


def pick_exact_name(payload: dict, legal_name: str) -> str | None:
    """LEI of the single ACTIVE record whose legal name equals legal_name (case-insensitive)."""
    target = " ".join(legal_name.split()).casefold()
    hits = [lei for lei, rec in parse_lei_records(payload).items()
            if rec["status"] == "ACTIVE" and " ".join((rec["legal_name"] or "").split()).casefold() == target]
    return hits[0] if len(hits) == 1 else None


def leis_by_name(names: dict[str, str], data_dir: Path = DATA_DIR, session=None) -> dict[str, str]:
    """{ISIN: LEI} for ISINs missing from the mapping file (it does not cover every
    national numbering agency, e.g. Finland), on an exact legal-name match only."""
    from ingest.batching import RateLimiter

    cache_path = data_dir / "lei_by_name.json"
    cache: dict[str, str | None] = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    todo = sorted(set(names.values()) - cache.keys())
    if todo:
        session = session or _session()
        limiter = RateLimiter(REQUESTS_PER_MINUTE)
        for name in todo:
            limiter.acquire()
            resp = session.get(LEI_RECORDS_URL, timeout=60, params={
                "filter[entity.legalName]": name, "page[size]": 10})
            resp.raise_for_status()
            cache[name] = pick_exact_name(resp.json(), name)
        data_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=0, sort_keys=True))
    return {isin: cache[name] for isin, name in names.items() if cache.get(name)}


def legal_countries(isins: set[str], names: dict[str, str] | None = None,
                    data_dir: Path = DATA_DIR) -> dict[str, tuple[str, str | None, str]]:
    """{ISIN: (LEI, legal_country, lei_method)} for every ISIN GLEIF knows. `names`
    ({ISIN: legal name}) enables the exact-name fallback for ISINs the file lacks."""
    session = _session()
    found = {i: (lei, "isin_mapping") for i, lei in isin_to_lei(isins, data_dir, session).items()}
    rest = {i: n for i, n in (names or {}).items() if i in isins and i not in found}
    found |= {i: (lei, "legal_name") for i, lei in leis_by_name(rest, data_dir, session).items()}
    records = lei_records({lei for lei, _ in found.values()}, data_dir, session)
    return {isin: (lei, records.get(lei, {}).get("legal_country"), method)
            for isin, (lei, method) in found.items()}

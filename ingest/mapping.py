"""ISIN → yfinance ticker mapping for the STOXX Europe 600 composition (specs S5, S5b).

For every row of the latest pea_raw.stoxx600_composition_raw version:

1. the iShares exchange label is mapped to a MIC, the MIC to a Yahoo suffix, and the
   iShares ticker ("NOVO B", "BT.A") to a Yahoo symbol ("NOVO-B.CO", "BT-A.L");
2. seeds/ticker_mapping_overrides.csv wins over everything for the cases the rule
   gets wrong (share classes, new listings, spin-offs);
3. the missing ISIN (the iShares export has none) comes from FinanceDatabase: first
   on the Yahoo symbol, then on name + country over all its listings;
4. GLEIF gives the LEI and the legal head-office country (ingest.gleif); a mismatch
   with the ISIN prefix is flagged `divergent` for data_quality.

Result: pea_raw.ticker_mapping, one row per composition row, merged on
(as_of_date, source_ticker, exchange), the composition key.

  python -m ingest.mapping [--dry-run] [--verify]

--verify (on demand, network) checks that each Yahoo ticker has a price over the last
7 days and a longName close to the source name, in batches of ≤ 50 at ≤ 60 requests/min.
"""
from __future__ import annotations

import argparse
import csv
import logging
import re
import sys
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from ingest.gleif import country_flag, isin_country
from ingest.stoxx600 import isin_checksum_ok

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
OVERRIDES_PATH = ROOT / "seeds" / "ticker_mapping_overrides.csv"
DATASET = "pea_raw"
SOURCE_TABLE = "stoxx600_composition_raw"
TABLE = "ticker_mapping"
PIPELINE_NAME = "ticker_mapping"
NAME_MATCH_MIN = 0.6     # similarity under which a symbol hit is distrusted
NAME_COUNTRY_MIN = 0.85  # stricter: a name match alone must be near-identical
MAX_UNMATCHED_SHARE = 0.02

# iShares exchange labels (lower-cased) → ISO 10383 MIC.
EXCHANGE_MIC: dict[str, str] = {
    "athens exchange s.a. cash market": "XATH",
    "bolsa de madrid": "XMAD",
    "borsa italiana": "XMIL",
    "deutsche boerse xetra": "XETR",
    "euronext amsterdam": "XAMS",
    "irish stock exchange - all market": "XDUB",
    "london stock exchange": "XLON",
    "nasdaq omx helsinki ltd.": "XHEL",
    "nasdaq omx nordic": "XSTO",  # Stockholm; Helsinki and Copenhagen have their own labels
    "nyse euronext - euronext brussels": "XBRU",
    "nyse euronext - euronext lisbon": "XLIS",
    "nyse euronext - euronext paris": "XPAR",
    "omx nordic exchange copenhagen a/s": "XCSE",
    "oslo bors asa": "XOSL",
    "six swiss exchange": "XSWX",
    "warsaw stock exchange/equities/main market": "XWAR",
    "wiener boerse ag": "XWBO",
    "xetra": "XETR",
}

# MIC → Yahoo Finance suffix. XLON and XSWX are not PEA eligible but are in the index.
MIC_SUFFIX: dict[str, str] = {
    "XPAR": ".PA", "XETR": ".DE", "XAMS": ".AS", "XMIL": ".MI", "XMAD": ".MC",
    "XBRU": ".BR", "XLIS": ".LS", "XHEL": ".HE", "XSTO": ".ST", "XCSE": ".CO",
    "XOSL": ".OL", "XWBO": ".VI", "XDUB": ".IR", "XWAR": ".WA", "XATH": ".AT",
    "XLON": ".L", "XSWX": ".SW",
}

# Words dropped before comparing company names.
_NAME_NOISE = {
    "AB", "AG", "ASA", "AS", "A/S", "SA", "SE", "NV", "PLC", "SPA", "S.P.A", "OYJ", "ABP",
    "PUBL", "LTD", "LIMITED", "GROUP", "HOLDING", "HOLDINGS", "THE", "INC", "CORP", "CO",
    "CLASS", "A", "B", "C", "REG", "REGISTERED", "SHS", "ORD", "SAB", "BHD", "KGAA", "SCA",
    "N.V", "S.A", "AND", "DE", "ET", "STAPLED", "UNITS", "PREF", "BV", "GMBH", "OY", "N",
    "AKTIENGESELLSCHAFT", "SOCIETE", "ANONYME",
}

# iShares "Location" names → ISO 3166 alpha-2 (the countries of the index).
COUNTRY_ISO2: dict[str, str] = {
    "Austria": "AT", "Belgium": "BE", "Denmark": "DK", "Finland": "FI", "France": "FR",
    "Germany": "DE", "Greece": "GR", "Ireland": "IE", "Italy": "IT", "Luxembourg": "LU",
    "Netherlands": "NL", "Norway": "NO", "Poland": "PL", "Portugal": "PT", "Spain": "ES",
    "Sweden": "SE", "Switzerland": "CH", "United Kingdom": "GB",
}


# ── Pure rules ────────────────────────────────────────────────────────────────

def exchange_to_mic(label: str | None) -> str | None:
    """MIC for an iShares exchange label, None when the label is unknown."""
    if not label:
        return None
    return EXCHANGE_MIC.get(re.sub(r"\s+", " ", label).strip().lower())


def yf_symbol(source_ticker: str, mic: str | None) -> str | None:
    """Yahoo symbol from an iShares ticker: spaces and dots become dashes, plus the
    MIC suffix ("NOVO B"+XCSE → "NOVO-B.CO", "BT.A"+XLON → "BT-A.L")."""
    suffix = MIC_SUFFIX.get(mic or "")
    base = re.sub(r"[\s.]+", "-", (source_ticker or "").strip().upper()).strip("-")
    if not suffix or not base:
        return None
    return base + suffix


def normalise_name(name: str | None) -> str:
    text = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().upper()
    text = text.replace("&", " AND ")
    tokens = [t.strip(".") for t in re.split(r"[\s,()\-]+", text)]
    return " ".join(t for t in tokens if t and t not in _NAME_NOISE and t + "." not in _NAME_NOISE)


def name_similarity(a: str | None, b: str | None) -> float:
    """0–1 score robust to legal suffixes, case, accents and word order."""
    na, nb = normalise_name(a), normalise_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    overlap = len(ta & tb) / min(len(ta), len(tb))
    prefix = 1.0 if na.startswith(nb) or nb.startswith(na) else 0.0
    return round(max(ratio, overlap * 0.95, prefix * 0.9), 3)


def strict_similarity(a: str | None, b: str | None) -> float:
    """Like name_similarity, but shared words count against the longer name, so
    "KESKO SUBSCRIPTION RIGHTS" does not match "Kesko Oyj"."""
    na, nb = normalise_name(a), normalise_name(b)
    if not na or not nb:
        return 0.0
    ta, tb = set(na.split()), set(nb.split())
    return round(max(SequenceMatcher(None, na, nb).ratio(), len(ta & tb) / max(len(ta), len(tb))), 3)


def symbol_hit_trusted(name_score: float, fd_isin: str | None, country: str | None) -> bool:
    """A FinanceDatabase hit on the exact Yahoo symbol is kept when the names agree, or
    when its ISIN is from the composition's country (abbreviations: "BMW", "PZU")."""
    if not fd_isin:
        return False
    return name_score >= NAME_MATCH_MIN or fd_isin[:2] == COUNTRY_ISO2.get(country or "")


@dataclass(frozen=True)
class Override:
    source_ticker: str
    mic: str
    yf_ticker: str | None
    isin: str | None
    note: str


def read_overrides(path: Path = OVERRIDES_PATH) -> dict[tuple[str, str], Override]:
    """Overrides keyed on (source_ticker, mic); blank fields leave the rule's value."""
    out: dict[tuple[str, str], Override] = {}
    if not path.exists():
        return out
    with path.open(newline="") as fh:
        for row in csv.DictReader(fh):
            ov = Override(row["source_ticker"].strip(), row["mic"].strip().upper(),
                          row.get("yf_ticker", "").strip() or None,
                          row.get("isin", "").strip().upper() or None,
                          row.get("note", "").strip())
            if ov.isin and not isin_checksum_ok(ov.isin):
                raise ValueError(f"override {ov.source_ticker}: invalid ISIN {ov.isin}")
            out[(ov.source_ticker, ov.mic)] = ov
    return out


@dataclass
class FdIndex:
    """FinanceDatabase equities reduced to what matching needs (built once)."""
    by_symbol: dict[str, tuple[str, str | None, str | None]]   # symbol → (name, isin, country)
    by_country: dict[str, list[tuple[str, str]]]               # country → [(name, isin)]

    @classmethod
    def from_frame(cls, frame) -> FdIndex:
        by_symbol, by_country = {}, {}
        for symbol, name, isin, country in zip(frame.index, frame["name"], frame["isin"],
                                               frame["country"]):
            isin = isin if isinstance(isin, str) and isin_checksum_ok(isin) else None
            country = country if isinstance(country, str) else None
            name = name if isinstance(name, str) else ""
            by_symbol[symbol] = (name, isin, country)
            if isin and country:
                by_country.setdefault(country, []).append((name, isin))
        return cls(by_symbol, by_country)

    def best_name_match(self, name: str, country: str | None) -> tuple[str | None, float]:
        """Most similar listing name in that country (valid ISIN, US ADR lines skipped)."""
        best, score = None, 0.0
        for cand, isin in self.by_country.get(country or "", []):
            if isin.startswith("US"):
                continue
            s = strict_similarity(name, cand)
            if s > score:
                best, score = isin, s
        return best, score

    def name_of(self, isin: str) -> str | None:
        for name, other, _ in self.by_symbol.values():
            if other == isin:
                return name or None
        return None


@dataclass
class Mapping:
    as_of_date: date
    source_ticker: str
    source_name: str
    exchange: str
    mic: str | None
    yf_ticker: str | None
    isin: str | None
    isin_source: str | None          # file | financedatabase | override
    match_method: str                # override | symbol | name_country | rule_only | unmatched
    name_score: float | None = None
    reference_name: str | None = None  # FinanceDatabase name of the matched listing
    lei: str | None = None
    lei_method: str | None = None    # isin_mapping | legal_name
    legal_country: str | None = None
    isin_country: str | None = None
    country_flag: str = "unknown"    # match | divergent | unknown


def match_row(row: dict, fd: FdIndex, overrides: dict[tuple[str, str], Override]) -> Mapping:
    """Map one composition row. Precedence: override > file ISIN > FinanceDatabase
    symbol hit with a plausible name > name + country > rule-built symbol only."""
    ticker, label = row["ticker"], row["exchange"]
    mic = exchange_to_mic(label)
    m = Mapping(row["as_of_date"], ticker, row["name"], label, mic, yf_symbol(ticker, mic),
                None, None, "unmatched")
    file_isin = (row.get("isin") or "").strip().upper() or None
    if file_isin and isin_checksum_ok(file_isin):
        m.isin, m.isin_source = file_isin, "file"

    ov = overrides.get((ticker, mic or ""))
    if ov:
        m.yf_ticker = ov.yf_ticker or m.yf_ticker
        if ov.isin:
            m.isin, m.isin_source = ov.isin, "override"
        m.match_method = "override"

    hit = fd.by_symbol.get(m.yf_ticker or "")
    if hit:
        m.name_score = name_similarity(row["name"], hit[0])
        m.reference_name = hit[0] or None
    if m.isin is None and hit and symbol_hit_trusted(m.name_score, hit[1], row.get("country")):
        m.isin, m.isin_source = hit[1], "financedatabase"
        m.match_method = "override" if ov else "symbol"
    if m.isin is None:
        isin, score = fd.best_name_match(row["name"], row.get("country"))
        if isin and score >= NAME_COUNTRY_MIN:
            m.isin, m.isin_source, m.name_score = isin, "financedatabase", score
            m.match_method = "override" if ov else "name_country"
            m.reference_name = fd.name_of(isin)
    if m.isin and not ov and m.match_method == "unmatched":
        m.match_method = "symbol" if hit else "rule_only"  # ISIN came from the file
    if m.yf_ticker is None or (m.isin is None and not ov):
        m.match_method = "unmatched"
    m.isin_country = isin_country(m.isin)
    return m


def attach_gleif(mappings: list[Mapping], legal: dict[str, tuple[str, str | None, str]]) -> None:
    """Fill lei / lei_method / legal_country / country_flag in place from
    {ISIN: (LEI, country, method)}."""
    for m in mappings:
        lei, cc, method = legal.get(m.isin or "", (None, None, None))
        m.lei, m.legal_country, m.lei_method = lei, cc, method
        m.country_flag = country_flag(m.isin_country, cc)


def unmatched(mappings: list[Mapping]) -> list[Mapping]:
    return [m for m in mappings if m.match_method == "unmatched"]


# ── I/O ───────────────────────────────────────────────────────────────────────

def read_composition(as_of: date | None = None) -> list[dict]:
    """Latest (or the given) composition version from Neon."""
    import os

    from sqlalchemy import create_engine, text

    engine = create_engine(os.environ["DATABASE_URL"])
    sql = (f"select as_of_date, ticker, name, exchange, country, isin from {DATASET}.{SOURCE_TABLE} "
           f"where as_of_date = coalesce(:d, (select max(as_of_date) from {DATASET}.{SOURCE_TABLE})) "
           "order by ticker, exchange")
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(sql), {"d": as_of})]


def load_fd_index() -> FdIndex:
    import financedatabase as fdb

    return FdIndex.from_frame(fdb.Equities().select())


def to_records(mappings: list[Mapping]) -> list[dict]:
    loaded_at = datetime.now().astimezone()
    return [{**asdict(m), "loaded_at": loaded_at} for m in mappings]


def make_pipeline(destination=None, pipelines_dir=None):
    import dlt

    from ingest.yahoo_prices import make_destination

    return dlt.pipeline(pipeline_name=PIPELINE_NAME,
                        destination=destination if destination is not None else make_destination(),
                        dataset_name=DATASET, pipelines_dir=pipelines_dir)


def load(records: list[dict], pipeline):
    import dlt

    nullable_text = {"data_type": "text", "nullable": True}
    resource = dlt.resource(
        records, name=TABLE, write_disposition="merge",
        primary_key=("as_of_date", "source_ticker", "exchange"),
        columns={"as_of_date": {"data_type": "date"}, "name_score": {"data_type": "double"},
                 **{c: nullable_text for c in ("mic", "yf_ticker", "isin", "isin_source", "lei", "lei_method",
                                               "reference_name",
                                               "legal_country", "isin_country")}})
    return pipeline.run(resource)


# ── Verification (on demand, network) ────────────────────────────────────────

def verify(mappings: list[Mapping], batch_size: int = 50, per_minute: float = 60) -> list[dict]:
    """Price over the last 7 days and longName similarity for each mapped ticker."""
    import yfinance as yf

    from ingest.batching import RateLimiter, batches

    limiter = RateLimiter(per_minute)
    by_ticker = {m.yf_ticker: m for m in mappings if m.yf_ticker}
    results = []
    end = date.today() + timedelta(days=1)
    for batch in batches(sorted(by_ticker), min(batch_size, 50)):
        limiter.acquire()
        prices = yf.download(batch, start=end - timedelta(days=8), end=end, progress=False,
                             auto_adjust=False, group_by="ticker", threads=False)
        for t in batch:
            try:
                has_price = bool(prices[t]["Close"].notna().any())
            except KeyError:
                has_price = False
            limiter.acquire()
            try:
                long_name = yf.Ticker(t).info.get("longName")
            except Exception:  # noqa: BLE001 — Yahoo errors are reported, not fatal
                long_name = None
            score = name_similarity(by_ticker[t].source_name, long_name)
            results.append({"yf_ticker": t, "has_price": has_price, "long_name": long_name,
                            "name_score": score,
                            "ok": has_price and score >= NAME_MATCH_MIN})
    return results


# ── CLI ───────────────────────────────────────────────────────────────────────

def build(rows: list[dict], fd: FdIndex, overrides, with_gleif: bool = True) -> list[Mapping]:
    mappings = [match_row(r, fd, overrides) for r in rows]
    if with_gleif:
        from ingest.gleif import legal_countries

        names = {m.isin: m.reference_name for m in mappings if m.isin and m.reference_name}
        attach_gleif(mappings, legal_countries({m.isin for m in mappings if m.isin}, names))
    return mappings


def summary(mappings: list[Mapping]) -> str:
    from collections import Counter

    lines = [f"rows={len(mappings)}",
             "match_method: " + ", ".join(f"{k}={v}" for k, v in
                                          sorted(Counter(m.match_method for m in mappings).items())),
             "country_flag: " + ", ".join(f"{k}={v}" for k, v in
                                          sorted(Counter(m.country_flag for m in mappings).items()))]
    miss = unmatched(mappings)
    lines.append(f"unmatched={len(miss)} ({len(miss) / max(len(mappings), 1):.1%})")
    lines += [f"  - {m.source_ticker} @ {m.exchange}: {m.source_name}" for m in miss]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Map the STOXX 600 composition to Yahoo tickers.")
    parser.add_argument("--dry-run", action="store_true", help="map and report, load nothing")
    parser.add_argument("--verify", action="store_true",
                        help="also check prices and longName on Yahoo (slow, network)")
    parser.add_argument("--as-of", type=date.fromisoformat, help="composition version (default: latest)")
    args = parser.parse_args(argv)
    from dotenv import load_dotenv
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s — %(message)s")

    rows = read_composition(args.as_of)
    if not rows:
        logger.error("no composition rows in %s.%s", DATASET, SOURCE_TABLE)
        return 1
    mappings = build(rows, load_fd_index(), read_overrides())
    print(summary(mappings))
    for m in mappings:
        if m.country_flag == "divergent":
            print(f"  divergent: {m.source_ticker} isin={m.isin_country} legal={m.legal_country}")
    if args.verify:
        bad = [r for r in verify(mappings) if not r["ok"]]
        print(f"verify: {len(bad)} ticker(s) failed")
        for r in bad:
            print(f"  - {r['yf_ticker']}: price={r['has_price']} longName={r['long_name']!r} "
                  f"score={r['name_score']}")
    if not args.dry_run:
        logger.info("%s", load(to_records(mappings), make_pipeline()))
    share = len(unmatched(mappings)) / len(mappings)
    if share > MAX_UNMATCHED_SHARE:
        logger.warning("unmatched share %.1f %% above the %.0f %% target",
                       share * 100, MAX_UNMATCHED_SHARE * 100)
    return 0


if __name__ == "__main__":
    sys.exit(main())

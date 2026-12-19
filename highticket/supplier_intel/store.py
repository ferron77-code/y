"""SQLite store (Spidra guide step 5d), extended for the High Ticket build.

Tables:
  suppliers      one row per supplier domain (the merged record)
  facts          one row per field, with its source page and grounding verdict
  source_pages   every page read, with its job id
  supplier_sets  which query set (category) found a supplier, with that
                 category's retail price band, so the $1,000+ floor can filter
  reviews        a person's verdicts from the worksheet
  runs           one row per pipeline run: what it did and what it cost
  supplier_search  FTS5 full-text index over name, offering, categories, place
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS suppliers (
    domain TEXT PRIMARY KEY, name TEXT, offering TEXT, categories TEXT,
    business_type TEXT, dealer_program_text TEXT, affiliate_program_text TEXT,
    partner_model TEXT,
    address_text TEXT, city TEXT, region TEXT, country_text TEXT, country_code TEXT,
    conflicts TEXT, status TEXT DEFAULT 'active',
    first_seen TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS source_pages (
    url TEXT PRIMARY KEY, domain TEXT, role TEXT, job_id TEXT, fetched_at TEXT,
    status TEXT, problem TEXT);
CREATE TABLE IF NOT EXISTS facts (
    domain TEXT, field TEXT, value TEXT, source_url TEXT, job_id TEXT, grounding TEXT,
    checked_at TEXT, PRIMARY KEY (domain, field));
CREATE TABLE IF NOT EXISTS supplier_sets (
    domain TEXT, query_set TEXT, category TEXT,
    price_band_low REAL, price_band_high REAL, price_band_source TEXT,
    queries TEXT, best_position INTEGER, country_hint TEXT,
    first_seen TEXT, last_seen TEXT, last_found_by_search TEXT,
    PRIMARY KEY (domain, query_set));
CREATE TABLE IF NOT EXISTS reviews (
    domain TEXT, field TEXT, value TEXT, verified TEXT, notes TEXT, reviewed_at TEXT,
    PRIMARY KEY (domain, field, value));
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, query_set TEXT, mode TEXT, started_at TEXT, finished_at TEXT,
    results INTEGER, candidates INTEGER, selected INTEGER, saved INTEGER,
    credits_search INTEGER, credits_map INTEGER, credits_extract INTEGER, credits_text INTEGER,
    run_dir TEXT, summary TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS supplier_search USING fts5(
    domain UNINDEXED, name, offering, categories, city, region,
    tokenize='porter unicode61 remove_diacritics 2');
"""

COLUMNS = (
    "domain", "name", "offering", "categories", "business_type", "dealer_program_text",
    "affiliate_program_text", "partner_model",
    "address_text", "city", "region", "country_text", "country_code",
)
TRACKED = (
    "name", "offering", "business_type", "dealer_program_text", "affiliate_program_text",
    "partner_model",
    "address_text", "city", "region", "country_code",
)
PAGE_COLUMNS = ("url", "role", "job_id", "status", "problem")
FACT_COLUMNS = ("value", "source_url", "job_id", "grounding")
INDEXED = ("name", "offering", "categories", "city", "region")


def open_db(path: str | Path = ":memory:") -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path))
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA_SQL)
    _add_missing_columns(db)
    return db


# Columns added after a dataset may already exist: added in place, nothing lost.
# origin: NULL for a supplier the pipeline scraped, 'research' for one added by
# hand from research (hq import-research) and not yet scraped.
LATER_COLUMNS = {"suppliers": {"affiliate_program_text": "TEXT", "partner_model": "TEXT",
                               "origin": "TEXT"}}


def _add_missing_columns(db) -> None:
    for table, columns in LATER_COLUMNS.items():
        have = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    db.commit()


def pick(source: dict, keys) -> dict:
    return {key: source.get(key) for key in keys}


def put(db, table: str, values: dict) -> None:
    """Insert or replace one row, whatever columns it has. Table names are ours, not input."""
    marks = ", ".join(":" + name for name in values)
    db.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(values)}) VALUES ({marks})", values)


def save_supplier(db, row: dict, record: dict, pages: list[dict], now: str) -> None:
    """Upsert one supplier, its pages and one fact per field. first_seen survives a refresh."""
    domain = row["domain"]
    old = db.execute("SELECT first_seen FROM suppliers WHERE domain = ?", (domain,)).fetchone()
    seen = {"first_seen": old[0] if old else now, "last_seen": now, "status": "active"}
    conflicts = {"conflicts": json.dumps(record.get("conflicts") or [], ensure_ascii=False)}
    put(db, "suppliers", dict.fromkeys(COLUMNS) | row | seen | conflicts)
    for page in pages:
        put(db, "source_pages", pick(page, PAGE_COLUMNS) | {"domain": domain, "fetched_at": now})
    db.execute("DELETE FROM facts WHERE domain = ?", (domain,))
    for name, fact in record["fields"].items():
        if fact:
            put(db, "facts", pick(fact, FACT_COLUMNS) | {"domain": domain, "field": name, "checked_at": now})
    db.execute("DELETE FROM supplier_search WHERE domain = ?", (domain,))
    put(db, "supplier_search", pick(row, INDEXED) | {"domain": domain})


def link_set(db, domain: str, qs, candidate, now: str) -> None:
    """Record that this query set (category) covers this supplier, with its price band."""
    old = db.execute(
        "SELECT first_seen, last_found_by_search FROM supplier_sets WHERE domain = ? AND query_set = ?",
        (domain, qs.name),
    ).fetchone()
    found = bool(candidate.queries)
    put(db, "supplier_sets", {
        "domain": domain, "query_set": qs.name, "category": qs.category,
        "price_band_low": qs.price_band_low, "price_band_high": qs.price_band_high,
        "price_band_source": qs.price_band_source,
        "queries": ",".join(candidate.queries), "best_position": candidate.best_position,
        "country_hint": candidate.country_hint,
        "first_seen": old[0] if old else now, "last_seen": now,
        "last_found_by_search": now if found else (old[1] if old else None),
    })


def apply_blocks(db, query_sets) -> list[str]:
    """Mark every domain a query set blocks as 'blocked' (kept, never deleted; a
    later unblock + refresh brings it back to 'active')."""
    blocked = sorted({d for qs in query_sets for d in qs.block_domains})
    for domain in blocked:
        db.execute("UPDATE suppliers SET status = 'blocked' WHERE domain = ?", (domain,))
    db.commit()
    return blocked


def mark_unreachable(db, domain: str) -> None:
    db.execute("UPDATE suppliers SET status = 'unreachable' WHERE domain = ?", (domain,))


def rows_for_set(db, query_set: str, scraped_only: bool = False) -> dict[str, dict]:
    """{domain: supplier row} for every supplier a query set covers. scraped_only
    leaves out suppliers added from research, so a refresh never spends credits on
    them unless they are pinned in query_sets.toml."""
    sql = (
        "SELECT s.* FROM suppliers s JOIN supplier_sets m ON m.domain = s.domain "
        "WHERE m.query_set = ?" + (" AND s.origin IS NULL" if scraped_only else "")
    )
    return {r["domain"]: dict(r) for r in db.execute(sql, (query_set,))}


def home_urls(db, domains) -> dict[str, str]:
    out = {}
    for d in domains:
        r = db.execute(
            "SELECT url FROM source_pages WHERE domain = ? AND role = 'home' LIMIT 1", (d,)
        ).fetchone()
        if r:
            out[d] = r[0]
    return out


def diff_runs(old: dict[str, dict], new: dict[str, dict]) -> dict:
    """old, new: {domain: row}. -> what was added, what disappeared, which fields changed."""
    changed = [
        {"domain": d, "field": f, "old": old[d].get(f), "new": new[d].get(f)}
        for d in sorted(old.keys() & new.keys())
        for f in TRACKED
        if old[d].get(f) != new[d].get(f)
    ]
    return {
        "added": sorted(new.keys() - old.keys()),
        "removed": sorted(old.keys() - new.keys()),
        "changed": changed,
    }


def search(db, text: str = "", country: str | None = None, min_price: float | None = None,
           query_set: str | None = None, limit: int = 20,
           include_blocked: bool = False) -> list[dict]:
    """Ranked full-text search, filterable by country code, price floor and query set.

    The price floor matches a supplier when the top of a category band it belongs
    to reaches the floor (some of that category sells at the floor or above)."""
    words = re.findall(r"\w+", text or "")
    match = " ".join(f'"{w}"*' if len(w) >= 3 else f'"{w}"' for w in words)
    where, params = [], []
    if not include_blocked:
        where.append("COALESCE(s.status, 'active') != 'blocked'")
    if match:
        where.append("supplier_search MATCH ?")
        params.append(match)
    if country:
        where.append("s.country_code = ?")
        params.append(country.upper())
    if min_price is not None or query_set:
        cond = ["m.domain = s.domain"]
        if min_price is not None:
            cond.append("COALESCE(m.price_band_high, m.price_band_low) >= ?")
            params.append(min_price)
        if query_set:
            cond.append("m.query_set = ?")
            params.append(query_set)
        where.append(f"EXISTS (SELECT 1 FROM supplier_sets m WHERE {' AND '.join(cond)})")
    sql = (
        "SELECT s.domain, s.name, s.business_type, s.partner_model, s.city, s.region, s.country_code, "
        "s.offering, s.status, s.last_seen, s.origin, "
        "(SELECT group_concat(m2.query_set || ' $' || CAST(m2.price_band_low AS INT) || '-' "
        "|| CAST(m2.price_band_high AS INT), '; ') FROM supplier_sets m2 "
        "WHERE m2.domain = s.domain) AS sets, "
        + ("bm25(supplier_search)" if match else "0") + " AS score "
        "FROM supplier_search JOIN suppliers s ON s.domain = supplier_search.domain "
        + ("WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY score, s.domain LIMIT ?"
    )
    params.append(limit)
    return [dict(r) for r in db.execute(sql, params)]


def supplier_detail(db, domain: str) -> dict | None:
    row = db.execute("SELECT * FROM suppliers WHERE domain = ?", (domain,)).fetchone()
    if not row:
        return None
    q = lambda sql: [dict(r) for r in db.execute(sql, (domain,))]  # noqa: E731
    return {
        "supplier": dict(row),
        "facts": q("SELECT field, value, grounding, source_url FROM facts WHERE domain = ? ORDER BY field"),
        "sets": q("SELECT query_set, category, price_band_low, price_band_high, queries, "
                  "first_seen, last_seen, last_found_by_search FROM supplier_sets WHERE domain = ?"),
        "pages": q("SELECT url, role, status, problem, fetched_at FROM source_pages WHERE domain = ?"),
        "reviews": q("SELECT field, value, verified, notes, reviewed_at FROM reviews WHERE domain = ?"),
    }


def import_reviews(db, rows: list[dict], now: str) -> int:
    """Store a person's verdicts from a filled-in worksheet. Rows without a verdict are skipped."""
    n = 0
    for r in rows:
        if not (r.get("verified") or "").strip():
            continue
        put(db, "reviews", {
            "domain": r["domain"], "field": r["field"], "value": r.get("value"),
            "verified": r["verified"].strip(), "notes": r.get("notes", ""), "reviewed_at": now,
        })
        n += 1
    db.commit()
    return n

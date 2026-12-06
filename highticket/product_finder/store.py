"""Phase 2 tables, in the same SQLite file as the supplier dataset.

  products          one row per product idea (from the research prompt's CSV)
  product_keywords  the keywords that measure a product's demand
  keyword_demand    search numbers imported from Keyword Planner / Semrush / CSV
  verifications     margin and MAP, entered by a person from a dealer price list
                    or quote, never scraped or guessed
  product_scores    the latest verdict per product, with every reason
"""

from __future__ import annotations

import json
import re

from supplier_intel import store as supplier_store

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS products (
    product_id TEXT PRIMARY KEY, name TEXT, category TEXT, query_set TEXT, bucket TEXT,
    typical_price_usd REAL, price_low_usd REAL, price_high_usd REAL, price_source TEXT,
    reason_hot TEXT, example_stores TEXT, top_brands TEXT, complementary TEXT,
    store_name_ideas TEXT, notes TEXT, added_at TEXT, source_file TEXT);
CREATE TABLE IF NOT EXISTS product_keywords (
    product_id TEXT, keyword TEXT, is_primary INTEGER, PRIMARY KEY (product_id, keyword));
CREATE TABLE IF NOT EXISTS keyword_demand (
    keyword TEXT PRIMARY KEY, monthly_volume REAL, volume_low REAL, volume_high REAL,
    series TEXT, months TEXT, cpc_high REAL, competition TEXT,
    source TEXT, imported_at TEXT, source_file TEXT);
CREATE TABLE IF NOT EXISTS verifications (
    product_id TEXT PRIMARY KEY, brand TEXT, dealer_cost_usd REAL, retail_price_usd REAL,
    margin_pct REAL, map_enforced TEXT, notes TEXT, verified_by TEXT, verified_at TEXT);
CREATE TABLE IF NOT EXISTS product_scores (
    product_id TEXT PRIMARY KEY, status TEXT, fails TEXT, checks TEXT, flags TEXT,
    price_usd REAL, demand REAL, demand_keyword TEXT, trend_pct REAL, seasonal INTEGER,
    peak_months TEXT, margin_pct REAL, map_enforced TEXT, suppliers INTEGER,
    dealer_suppliers INTEGER, supplier_domains TEXT, scored_at TEXT);
"""


def open_db(path):
    db = supplier_store.open_db(path)
    db.executescript(SCHEMA_SQL)
    return db


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def norm_keyword(text: str) -> str:
    return " ".join((text or "").lower().split())


def upsert_product(db, row: dict, keywords: list[str], now: str, source_file: str) -> str:
    pid = row.get("product_id") or slug(row["name"])
    old = db.execute("SELECT added_at FROM products WHERE product_id = ?", (pid,)).fetchone()
    supplier_store.put(db, "products", row | {
        "product_id": pid, "added_at": old[0] if old else now, "source_file": source_file})
    db.execute("DELETE FROM product_keywords WHERE product_id = ?", (pid,))
    for n, kw in enumerate(dict.fromkeys(norm_keyword(k) for k in keywords if k.strip())):
        supplier_store.put(db, "product_keywords",
                           {"product_id": pid, "keyword": kw, "is_primary": int(n == 0)})
    return pid


def put_demand(db, rec: dict, now: str, source: str, source_file: str) -> None:
    supplier_store.put(db, "keyword_demand", {
        "keyword": norm_keyword(rec["keyword"]),
        "monthly_volume": rec.get("monthly_volume"),
        "volume_low": rec.get("volume_low"), "volume_high": rec.get("volume_high"),
        "series": json.dumps(rec.get("series") or []), "months": json.dumps(rec.get("months") or []),
        "cpc_high": rec.get("cpc_high"), "competition": rec.get("competition"),
        "source": source, "imported_at": now, "source_file": source_file,
    })


def demand_for(db, keyword: str) -> dict | None:
    r = db.execute("SELECT * FROM keyword_demand WHERE keyword = ?", (norm_keyword(keyword),)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["series"], d["months"] = json.loads(d["series"] or "[]"), json.loads(d["months"] or "[]")
    return d

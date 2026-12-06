"""Import product ideas (from the research prompt) and verifications (from a person)."""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from . import store
from .demand import number

IDEA_COLUMNS = (
    "name", "category", "bucket", "typical_price_usd", "price_low_usd", "price_high_usd",
    "price_source", "keywords", "query_set", "top_brands", "example_stores", "reason_hot",
    "complementary", "store_name_ideas", "notes",
)
VERIFY_COLUMNS = (
    "product", "brand", "dealer_cost_usd", "retail_price_usd", "margin_pct", "map_enforced",
    "notes", "verified_by", "verified_at",
)
TEXT = ("name", "category", "bucket", "price_source", "query_set", "top_brands", "example_stores",
        "reason_hot", "complementary", "store_name_ideas", "notes")


def read_csv(path: Path) -> list[dict]:
    """A CSV file, or a pasted chat answer that contains one: everything before the
    header line (the line starting with 'name,' or 'product,') is ignored, and so
    are ``` fences."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    start = next((i for i, l in enumerate(lines)
                  if re.match(r"^\s*\"?(name|product)\"?\s*,", l, re.I)), 0)
    end = next((i for i in range(start, len(lines)) if lines[i].strip().startswith("```")), len(lines))
    rows = list(csv.DictReader(io.StringIO("\n".join(lines[start:end]))))
    return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()} for r in rows]


def import_ideas(db, path: Path, now: str) -> list[str]:
    ids = []
    for r in read_csv(path):
        if not r.get("name"):
            continue
        row = {k: (r.get(k) or None) for k in TEXT}
        for k in ("typical_price_usd", "price_low_usd", "price_high_usd"):
            row[k] = number(r.get(k))
        keywords = [k for k in re.split(r"[;|\n]", r.get("keywords", "")) if k.strip()]
        ids.append(store.upsert_product(db, row, keywords, now, Path(path).name))
    db.commit()
    return ids


def import_verifications(db, path: Path, now: str) -> tuple[int, list[str]]:
    """-> (stored, products not found). A row names its product by name or id."""
    stored, unknown = 0, []
    for r in read_csv(path):
        ref = r.get("product") or r.get("name") or ""
        pid = store.slug(ref)
        if not db.execute("SELECT 1 FROM products WHERE product_id = ?", (pid,)).fetchone():
            if ref:
                unknown.append(ref)
            continue
        margin = (r.get("margin_pct") or "").rstrip("%")
        store.supplier_store.put(db, "verifications", {
            "product_id": pid, "brand": r.get("brand") or None,
            "dealer_cost_usd": number(r.get("dealer_cost_usd")),
            "retail_price_usd": number(r.get("retail_price_usd")),
            "margin_pct": number(margin),
            "map_enforced": (r.get("map_enforced") or "unknown").lower(),
            "notes": r.get("notes") or None, "verified_by": r.get("verified_by") or None,
            "verified_at": r.get("verified_at") or now,
        })
        stored += 1
    db.commit()
    return stored, unknown

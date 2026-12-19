"""CSV imports: research findings, dealer terms and contacts.

Research rows add suppliers and distributors that the scraper has not visited
yet (origin 'research'), or add notes to ones it has. A scraped record is never
overwritten by research: the notes sit beside it, each with its source link."""

from __future__ import annotations

import csv
from pathlib import Path

from supplier_intel import store as supplier_store

from . import store

RESEARCH_COLUMNS = (
    "domain", "name", "business_type", "partner_model", "query_sets", "offering",
    "dealer_program_text", "affiliate_program_text", "program_url", "city", "region",
    "country_code", "source_url", "notes",
)
TERMS_COLUMNS = ("domain", "dealer_margin_pct", "dealer_pricing", "map_policy", "min_order",
                 "application_url", "notes", "source", "verified_by", "verified_at")
CONTACT_COLUMNS = ("domain", "kind", "label", "value", "source", "added_by")
NOTE_FIELDS = ("business_type", "partner_model", "offering", "dealer_program_text",
               "affiliate_program_text", "program_url", "notes")
PARTNER_MODELS = ("dealer", "affiliate", "both", "unknown")


def read_rows(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        return [{(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
                for r in csv.DictReader(fh)]


def import_research(db, path: Path, query_sets: dict, now: str) -> dict:
    """-> {"added": [...], "noted": [...]}."""
    added, noted = [], []
    for r in read_rows(path):
        domain = store.clean_domain(r.get("domain"))
        if not domain:
            continue
        model = (r.get("partner_model") or "unknown").lower()
        if model not in PARTNER_MODELS:
            raise ValueError(f"{domain}: partner_model must be one of {', '.join(PARTNER_MODELS)}")
        exists = db.execute("SELECT origin FROM suppliers WHERE domain = ?", (domain,)).fetchone()
        if not exists or exists["origin"] == "research":
            row = dict.fromkeys(supplier_store.COLUMNS) | {
                "domain": domain, "name": r.get("name") or domain,
                "offering": r.get("offering") or None,
                "categories": r.get("query_sets", "").replace(";", ", ") or None,
                "business_type": (r.get("business_type") or "unknown").lower(),
                "dealer_program_text": r.get("dealer_program_text") or None,
                "affiliate_program_text": r.get("affiliate_program_text") or None,
                "partner_model": model, "city": r.get("city") or None,
                "region": r.get("region") or None,
                "country_code": (r.get("country_code") or "").upper() or None,
            }
            old = db.execute("SELECT first_seen FROM suppliers WHERE domain = ?", (domain,)).fetchone()
            supplier_store.put(db, "suppliers", row | {
                "conflicts": "[]", "status": "active", "origin": "research",
                "first_seen": old[0] if old else now, "last_seen": now})
            db.execute("DELETE FROM supplier_search WHERE domain = ?", (domain,))
            supplier_store.put(db, "supplier_search",
                               supplier_store.pick(row, supplier_store.INDEXED) | {"domain": domain})
            for name in filter(None, (s.strip() for s in r.get("query_sets", "").split(";"))):
                qs = query_sets.get(name)
                if not qs:
                    raise ValueError(f"{domain}: unknown query set {name!r}")
                supplier_store.put(db, "supplier_sets", {
                    "domain": domain, "query_set": qs.name, "category": qs.category,
                    "price_band_low": qs.price_band_low, "price_band_high": qs.price_band_high,
                    "price_band_source": qs.price_band_source, "queries": "",
                    "first_seen": now, "last_seen": now})
            added.append(domain)
        else:
            noted.append(domain)
        for field in NOTE_FIELDS:
            if r.get(field):
                supplier_store.put(db, "research_notes", {
                    "domain": domain, "field": field, "value": r[field],
                    "source_url": r.get("source_url") or None, "noted_at": now})
    db.commit()
    return {"added": added, "noted": noted}


def import_terms(db, path: Path, now: str) -> int:
    n = 0
    for r in read_rows(path):
        if r.get("domain"):
            store.put_terms(db, r["domain"], r, now)
            n += 1
    return n


def import_contacts(db, path: Path, now: str) -> tuple[int, list[str]]:
    """-> (stored, problems). A row that breaks the contact rule is skipped and reported."""
    n, problems = 0, []
    for i, r in enumerate(read_rows(path), start=2):
        if not r.get("domain"):
            continue
        try:
            store.add_contact(db, r["domain"], r.get("kind", ""), r.get("label"), r.get("value", ""),
                              r.get("source"), r.get("added_by"), now)
            n += 1
        except store.ContactError as e:
            problems.append(f"line {i}: {e}")
    return n, problems

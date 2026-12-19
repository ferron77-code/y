"""Supplier HQ tables, in the same SQLite file as the supplier dataset and the
product finder.

  research_notes   what research found about a supplier, with the source link.
                   Kept apart from the scraped facts, which a refresh rewrites.
  supplier_terms   dealer margin, pricing notes, MAP policy and minimums, entered
                   by a person from a dealer agreement or price list
  contacts         ways to reach a supplier, entered by a person, never scraped
  outreach         one card per supplier on the outreach board
  outreach_log     every stage change and note, oldest first
"""

from __future__ import annotations

import re

from product_finder import store as finder_store
from supplier_intel import store as supplier_store

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS research_notes (
    domain TEXT, field TEXT, value TEXT, source_url TEXT, noted_at TEXT,
    PRIMARY KEY (domain, field));
CREATE TABLE IF NOT EXISTS supplier_terms (
    domain TEXT PRIMARY KEY, dealer_margin_pct REAL, dealer_pricing TEXT, map_policy TEXT,
    min_order TEXT, application_url TEXT, notes TEXT, source TEXT,
    verified_by TEXT, verified_at TEXT);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT, kind TEXT, label TEXT, value TEXT,
    source TEXT, added_by TEXT, added_at TEXT);
CREATE TABLE IF NOT EXISTS outreach (
    domain TEXT PRIMARY KEY, stage TEXT, position INTEGER, next_step TEXT, next_date TEXT,
    notes TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS outreach_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, domain TEXT, at TEXT, from_stage TEXT,
    to_stage TEXT, note TEXT);
"""

STAGES = (
    ("to_contact", "To contact"),
    ("contacted", "Contacted"),
    ("replied", "Replied"),
    ("applied", "Applied"),
    ("approved", "Approved"),
    ("not_a_fit", "Not a fit"),
)
STAGE_KEYS = tuple(k for k, _ in STAGES)

# Which business types count as a distributor (sells to stores, not shoppers).
DISTRIBUTOR_TYPES = ("distributor", "wholesaler", "marketplace")

CONTACT_KINDS = ("role_email", "phone", "form", "person", "address")
MAP_POLICIES = ("enforced", "not enforced", "unknown")
# Shared inboxes. Anything else in a role_email is treated as a person's address.
ROLE_WORDS = (
    "info", "sales", "dealer", "dealers", "wholesale", "support", "contact", "hello", "hi",
    "partners", "partner", "partnerships", "orders", "b2b", "trade", "service", "customerservice",
    "help", "team", "office", "inquiries", "enquiries", "business", "retail", "retailers",
    "distribution", "distributors", "commercial", "marketing", "affiliates", "affiliate",
)


class ContactError(ValueError):
    pass


def open_db(path):
    db = finder_store.open_db(path)
    db.executescript(SCHEMA_SQL)
    return db


def clean_domain(text: str) -> str:
    d = (text or "").strip().lower()
    d = re.sub(r"^https?://", "", d).split("/")[0]
    return d.removeprefix("www.")


def check_contact(kind: str, value: str, source: str) -> None:
    """The brief's rule: no personal email addresses scraped or guessed. A shared
    inbox (sales@, dealers@) is fine. A person's own address, name or number is
    stored only as kind 'person' and only with a source saying where it came from,
    for example 'business card at trade show' or 'replied to my email'."""
    if kind not in CONTACT_KINDS:
        raise ContactError(f"kind must be one of {', '.join(CONTACT_KINDS)}")
    if not (value or "").strip():
        raise ContactError("value is empty")
    if kind == "role_email":
        local = value.strip().lower().split("@")[0]
        if "@" not in value or re.sub(r"[^a-z]", "", local) not in ROLE_WORDS:
            raise ContactError(
                f"{value} does not look like a shared inbox (sales@, dealers@, info@...). "
                "If it is a person's address, add it as kind 'person' with a source.")
    if kind == "person" and not (source or "").strip():
        raise ContactError("a person's details need a source: where you got them")


def add_contact(db, domain, kind, label, value, source, added_by, now) -> int:
    check_contact(kind, value, source)
    cur = db.execute(
        "INSERT INTO contacts (domain, kind, label, value, source, added_by, added_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (clean_domain(domain), kind, label or "", value.strip(), source or "", added_by or "", now))
    db.commit()
    return cur.lastrowid


def delete_contact(db, contact_id: int) -> None:
    db.execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
    db.commit()


def put_terms(db, domain: str, values: dict, now: str) -> None:
    domain = clean_domain(domain)
    map_policy = (values.get("map_policy") or "unknown").strip().lower()
    if map_policy not in MAP_POLICIES:
        raise ValueError(f"map_policy must be one of {', '.join(MAP_POLICIES)}")
    margin = values.get("dealer_margin_pct")
    margin = float(str(margin).rstrip("%")) if str(margin or "").strip() else None
    old = db.execute("SELECT * FROM supplier_terms WHERE domain = ?", (domain,)).fetchone()
    row = dict(old) if old else {}
    row.update({
        "domain": domain, "dealer_margin_pct": margin,
        "dealer_pricing": values.get("dealer_pricing") or None, "map_policy": map_policy,
        "min_order": values.get("min_order") or None,
        "application_url": values.get("application_url") or None,
        "notes": values.get("notes") or None, "source": values.get("source") or None,
        # Only a named person makes terms verified. Public-source rows keep both empty.
        "verified_by": values.get("verified_by") or None,
        "verified_at": (values.get("verified_at") or now) if values.get("verified_by") else None,
    })
    supplier_store.put(db, "supplier_terms", row)
    db.commit()


# ---- the outreach board

def card(db, domain: str):
    r = db.execute("SELECT * FROM outreach WHERE domain = ?", (domain,)).fetchone()
    return dict(r) if r else None


def _order(db, stage: str) -> list[str]:
    return [r[0] for r in db.execute(
        "SELECT domain FROM outreach WHERE stage = ? ORDER BY position, updated_at", (stage,))]


def _renumber(db, stage: str, domains: list[str]) -> None:
    for n, d in enumerate(domains):
        db.execute("UPDATE outreach SET position = ? WHERE domain = ?", (n, d))


def add_card(db, domain: str, now: str, stage: str = "to_contact") -> dict:
    domain = clean_domain(domain)
    if stage not in STAGE_KEYS:
        raise ValueError(f"unknown stage {stage!r}")
    if not db.execute("SELECT 1 FROM suppliers WHERE domain = ?", (domain,)).fetchone():
        raise KeyError(f"no supplier {domain!r}")
    if not card(db, domain):
        db.execute(
            "INSERT INTO outreach (domain, stage, position, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)", (domain, stage, len(_order(db, stage)), now, now))
        db.execute("INSERT INTO outreach_log (domain, at, from_stage, to_stage, note) "
                   "VALUES (?, ?, NULL, ?, 'added to board')", (domain, now, stage))
        db.commit()
    return card(db, domain)


def move_card(db, domain: str, stage: str, before: str | None, now: str) -> dict:
    """Put a card in `stage`, just above the card `before` (or at the bottom)."""
    if stage not in STAGE_KEYS:
        raise ValueError(f"unknown stage {stage!r}")
    old = card(db, domain) or add_card(db, domain, now)
    domains = [d for d in _order(db, stage) if d != domain]
    domains.insert(domains.index(before) if before in domains else len(domains), domain)
    db.execute("UPDATE outreach SET stage = ?, updated_at = ? WHERE domain = ?", (stage, now, domain))
    _renumber(db, stage, domains)
    if old["stage"] != stage:
        _renumber(db, old["stage"], [d for d in _order(db, old["stage"]) if d != domain])
        db.execute("INSERT INTO outreach_log (domain, at, from_stage, to_stage, note) "
                   "VALUES (?, ?, ?, ?, NULL)", (domain, now, old["stage"], stage))
    db.commit()
    return card(db, domain)


def update_card(db, domain: str, values: dict, now: str) -> dict:
    if not card(db, domain):
        add_card(db, domain, now)
    fields = {k: (values.get(k) or None) for k in ("next_step", "next_date", "notes") if k in values}
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        db.execute(f"UPDATE outreach SET {sets}, updated_at = ? WHERE domain = ?",
                   (*fields.values(), now, domain))
    if (values.get("log") or "").strip():
        db.execute("INSERT INTO outreach_log (domain, at, note) VALUES (?, ?, ?)",
                   (domain, now, values["log"].strip()))
    db.commit()
    return card(db, domain)


def remove_card(db, domain: str, now: str) -> None:
    old = card(db, domain)
    if old:
        db.execute("DELETE FROM outreach WHERE domain = ?", (domain,))
        _renumber(db, old["stage"], _order(db, old["stage"]))
        db.execute("INSERT INTO outreach_log (domain, at, from_stage, note) "
                   "VALUES (?, ?, ?, 'removed from board')", (domain, now, old["stage"]))
        db.commit()

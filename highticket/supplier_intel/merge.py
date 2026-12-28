"""Merge a supplier's pages into one record, with a source page for every field.

Pages will not always agree. Each field is taken from the page most likely to
have it; the page stays with the value, and a disagreement is recorded, not
hidden."""

from __future__ import annotations

import pycountry

from .extract import FIELDS

ROLE_ORDER = {
    "company_name": ("home", "about", "contact", "dealer"),
    "offering": ("home", "about", "dealer", "contact"),
    "dealer_program_text": ("dealer", "home", "about", "contact", "affiliate"),
    "affiliate_program_text": ("affiliate", "home", "dealer", "about", "contact"),
}
# an address is most likely on the contact page
DEFAULT_ORDER = ("contact", "about", "home", "dealer", "affiliate")


def squash(value) -> str:
    return " ".join(str(value).split()).casefold()


def usable(pages: list[dict]) -> list[dict]:
    return [p for p in pages if isinstance(p.get("content"), dict)]


def candidates_for(name: str, pages: list[dict]) -> list[tuple[str, dict]]:
    """Every non-empty value of one field, best page first: [(value, page)]."""
    order = ROLE_ORDER.get(name, DEFAULT_ORDER)
    ranked = sorted(pages, key=lambda p: order.index(p["role"]) if p["role"] in order else 9)
    return [(p["content"][name], p) for p in ranked if p["content"].get(name)]


def fact_of(seen):
    """The best value of a field and the page it came from, or None when no page has it."""
    if not seen:
        return None
    value, page = seen[0]
    return {"value": value, "source_url": page["url"], "job_id": page["job_id"]}


def categories_of(pages: list[dict]) -> list[str]:
    """Product categories from every page, one spelling each, the first seen."""
    unique: dict[str, str] = {}
    for page in pages:
        for category in page["content"].get("product_categories") or []:
            unique.setdefault(squash(category), category)
    return list(unique.values())[:6]


def business_type_of(pages: list[dict]) -> str:
    """The most specific type any own-site page states. manufacturer beats distributor
    beats retailer: a maker that also sells direct is still a maker."""
    seen = {p["content"].get("business_type") for p in pages}
    return next((t for t in ("manufacturer", "distributor", "retailer") if t in seen), "unknown")


def partner_model(fields: dict) -> str:
    """dealer / affiliate / both / unknown, from what the pages read actually say.
    'unknown' means the pages read did not say, not that there is no program."""
    dealer = bool(fields.get("dealer_program_text"))
    affiliate = bool(fields.get("affiliate_program_text"))
    return {(True, True): "both", (True, False): "dealer", (False, True): "affiliate"}.get(
        (dealer, affiliate), "unknown")


def merge_supplier(domain: str, pages: list[dict]) -> dict:
    """pages: dicts with url, role, job_id and content. -> one record with a source per field."""
    good = usable(pages)
    record = {
        "domain": domain,
        "fields": {},
        "conflicts": [],
        "categories": categories_of(good),
        "business_type": business_type_of(good),
        "page_types": sorted({p["content"].get("page_type") for p in good}),
    }
    for name in FIELDS:
        seen = candidates_for(name, good)
        record["fields"][name] = fact_of(seen)
        if len({squash(v) for v, _ in seen}) > 1:
            record["conflicts"].append(
                {"field": name, "values": [(v, p["url"]) for v, p in seen]}
            )
    record["partner_model"] = partner_model(
        {n: (f["value"] if f else None) for n, f in record["fields"].items()})
    return record


COUNTRY_ALIASES = {
    "us": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US", "united states": "US",
    "united states of america": "US", "america": "US",
    "uk": "GB", "united kingdom": "GB", "great britain": "GB", "england": "GB",
    "scotland": "GB", "wales": "GB", "northern ireland": "GB",
    "deutschland": "DE", "the netherlands": "NL", "holland": "NL", "nederland": "NL",
    "republic of ireland": "IE", "éire": "IE", "österreich": "AT", "schweiz": "CH",
    "españa": "ES", "italia": "IT", "suomi": "FI", "sverige": "SE", "méxico": "MX",
}


def resolve_country(text) -> str | None:
    """-> an ISO code, or None when the text is not a country we can name for sure."""
    key = " ".join((text or "").split()).casefold()
    if not key:
        return None
    if key in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[key]
    try:
        return pycountry.countries.lookup(key).alpha_2
    except LookupError:
        return None


def country_from_region(region) -> str | None:
    """'TN', 'Tennessee', 'ON', 'Ontario' -> 'US' / 'CA'. For when the country field
    came back as a ZIP code or a state name instead of a country."""
    key = " ".join((region or "").split()).casefold()
    if not key:
        return None
    for code in ("US", "CA"):
        for sub in pycountry.subdivisions.get(country_code=code):
            if key in (sub.code.split("-")[1].casefold(), sub.name.casefold()):
                return code
    return None


def to_row(record: dict) -> dict:
    """The flat suppliers-table row for one merged record."""
    f = {name: (fact["value"] if fact else None) for name, fact in record["fields"].items()}
    return {
        "domain": record["domain"],
        "name": f["company_name"],
        "offering": f["offering"],
        "categories": "; ".join(record["categories"]),
        "business_type": record["business_type"],
        "dealer_program_text": f["dealer_program_text"],
        "affiliate_program_text": f.get("affiliate_program_text"),
        "partner_model": record.get("partner_model", "unknown"),
        "address_text": f["address_text"],
        "city": f["city"],
        "region": f["region"],
        "country_text": f["country"],
        "country_code": resolve_country(f["country"]) or country_from_region(f["region"]),
    }

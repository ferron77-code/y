"""Find candidates with a query set, then reduce search results to one candidate
per supplier domain (Spidra guide steps 2 and 3)."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import tldextract

from .config import QuerySet

# Bundled public suffix list (no network), with private suffixes such as
# myshopify.com kept apart so two unrelated shops never merge into one supplier.
_EXTRACT = tldextract.TLDExtract(
    suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True
)


def registrable_domain(url: str) -> str:
    """The domain a supplier owns. Subdomains are dropped, shared platforms stay apart."""
    host = urlsplit(url if "//" in url else f"//{url}").hostname or ""
    found = _EXTRACT(host).top_domain_under_public_suffix
    # A suffix the list does not know: keep the last two labels.
    return found or ".".join(host.removeprefix("www.").split(".")[-2:])


# ---- search ----------------------------------------------------------------


def as_row(query_id: str, country: str, result) -> dict:
    return {
        "query_id": query_id,
        "country": country,
        "url": result.url,
        "title": result.title,
        "position": result.position,
    }


SPIDRA_MAX_EXCLUDE = 20  # the API refuses more than 20 excluded domains per search


def search_rows(client, qs: QuerySet, exclude: list[str], limit: int = 20) -> list[dict]:
    """One row per web result, tagged with the query that found it.

    The first 20 exclusions are enforced by Spidra; any beyond that are dropped
    here, so a long exclusion list never makes the request invalid."""
    sent, local = exclude[:SPIDRA_MAX_EXCLUDE], {registrable_domain(d) for d in exclude}
    rows = []
    for q in qs.queries:
        found = client.search(
            q.text, sources=["web"], limit=limit, country=q.country, exclude_domains=sent
        )
        rows += [
            as_row(q.id, q.country, r)
            for r in (found.data.web or [])
            if registrable_domain(r.url) not in local
        ]
    return rows


def search_credits(rows: list[dict]) -> int:
    """1 credit per 10 results returned, per query (what you pay depends on
    what comes back, not on the limit asked for)."""
    per_query: dict[str, int] = {}
    for r in rows:
        per_query[r["query_id"]] = per_query.get(r["query_id"], 0) + 1
    return sum(math.ceil(n / 10) for n in per_query.values())


# ---- flags: results that are probably not a supplier's own page --------------

LISTICLE = re.compile(
    r"\b(best|top \d+|top ten|\d+ (best|top)|list of|directory|compared?|comparison|guide|"
    r"factsheet|report|trends|archives|buyer's|reviews?|vs\.?|versus|ranked|ultimate)\b"
    r"|^\d+ |^\[pdf\]",
    re.I,
)
ARTICLE_PATH = re.compile(
    r"/(blogs?|news|articles?|guides?|insights|press|magazine|stories|resources|hub|files|"
    r"document|industry-analysis|tag|media-news|members|forum|forums|threads?|wiki|"
    r"best-[a-z-]+|reviews?)(/|$)|/(factsheet|what-is|top-\d+|how-it-works|how-to)",
    re.I,
)
INSTITUTION = re.compile(r"(\.(gov|edu|ac|mil)(\.[a-z]{2})?|^europa\.eu)$")


def flags_for(title: str | None, url: str) -> list[str]:
    """Why a result is probably not a supplier's own page: article, listicle, institution."""
    flags = ["listicle"] if LISTICLE.search(title or "") else []
    flags += ["article_path"] if ARTICLE_PATH.search(urlsplit(url).path) else []
    return flags + (["institution"] if INSTITUTION.search(registrable_domain(url)) else [])


# ---- one supplier, one domain ----------------------------------------------


@dataclass
class Candidate:
    domain: str
    url: str
    title: str
    queries: list = field(default_factory=list)
    country_hint: str = ""
    best_position: int = 99
    flags: list = field(default_factory=list)


def collect(rows: list[dict]) -> list[Candidate]:
    """rows: dicts with query_id, country, url, title, position -> one Candidate per domain.

    A domain is flagged only if EVERY result for it is flagged: a supplier with a
    blog post is still a supplier."""
    found: dict[str, Candidate] = {}
    for r in rows:
        domain, flags = registrable_domain(r["url"]), flags_for(r["title"], r["url"])
        if not domain:
            continue
        c = found.setdefault(domain, Candidate(domain, r["url"], r["title"], flags=flags))
        c.flags = sorted(set(c.flags) & set(flags))
        c.queries = sorted({*c.queries, r["query_id"]})
        if r["position"] < c.best_position:
            c.url, c.title = r["url"], r["title"]
            c.best_position, c.country_hint = r["position"], r["country"]
    return sorted(found.values(), key=lambda c: (c.best_position, c.domain))


def seed_brand_report(candidates: list[Candidate], brands: list[str]) -> dict[str, list[str]]:
    """Which named seed brands search surfaced. A match is the brand's own name as the
    domain (plunge.com for Plunge), or a page title that starts with the brand
    ("Clearlight® Saunas: ..."). Brand words that are also product words ("Plunge")
    would otherwise match every site in the category."""
    report = {}
    for brand in brands:
        key = re.sub(r"[^a-z0-9]", "", brand.lower())
        report[brand] = [
            c.domain
            for c in candidates
            if key and (
                c.domain.split(".")[0].replace("-", "") == key
                or re.sub(r"[^a-z0-9]", "", (c.title or "").lower()).startswith(key)
            )
        ]
    return report

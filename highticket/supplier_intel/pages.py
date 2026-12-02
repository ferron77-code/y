"""Map each supplier's site and pick the pages worth reading (Spidra guide step 5a).

Up to four pages per supplier: the home page, a contact (or about) page — the
address is usually there — a dealer-program page, which is what the outreach
step (Phase 3) needs most, and an affiliate-program page, since some brands
offer affiliates a commission instead of (or as well as) dealer terms."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from .discover import registrable_domain

LANG = re.compile(r"^/([a-z]{2})(/|$)")
CONTACT = re.compile(
    r"contact|kontakt|contacto|contatt|impressum|imprint|mentions-l[eé]gales|locations?|showroom",
    re.I,
)
ABOUT = re.compile(
    r"about|over-ons|ueber|uber-uns|über|a-propos|qui-sommes|company|who-we-are|our-story", re.I
)
# Best first: a page about BECOMING a dealer beats a dealer locator.
DEALER_PATTERNS = (
    re.compile(
        r"become-?an?-?(authorized-?)?(dealer|retailer|reseller|partner|distributor)|"
        r"(dealer|reseller|retailer|partner|trade|wholesale)s?-?"
        r"(program|application|inquir|signup|sign-up|opportunit|account)|wholesale",
        re.I,
    ),
    re.compile(r"dealers?|retailers?|distributors?|partners?", re.I),
)
AFFILIATE = re.compile(r"affiliat|ambassador|referral|refer-a-friend|influencer", re.I)


def drop_translations(urls: list[str]) -> list[str]:
    """Drop /de/... copies when the same page exists without the language prefix."""
    paths = {urlsplit(u).path or "/" for u in urls}

    def is_copy(url: str) -> bool:
        path = urlsplit(url).path or "/"
        return bool(LANG.match(path)) and (path[3:] or "/") in paths

    return [u for u in urls if not is_copy(u)]


def _first(urls: list[str], pattern: re.Pattern, skip: set[str]) -> str | None:
    return next((u for u in urls if u not in skip and pattern.search(urlsplit(u).path)), None)


def pick_pages(home_url: str, links: list[str], max_pages: int = 4) -> list[tuple[str, str]]:
    """-> [(url, role)]: home, then the best contact (else about) page, the best
    dealer-program page, then an affiliate-program page. Map returns best matches
    first, so order is kept."""
    domain = registrable_domain(home_url)
    parts = urlsplit(home_url if "//" in home_url else f"https://{home_url}")
    origin = f"{parts.scheme or 'https'}://{parts.netloc}/"
    own = [u for u in links if registrable_domain(u) == domain and u.rstrip("/") != origin[:-1]]
    urls = drop_translations(own)

    picks = [(origin, "home")]
    used: set[str] = set()
    contact = _first(urls, CONTACT, used) or _first(urls, ABOUT, used)
    if contact:
        role = "contact" if CONTACT.search(urlsplit(contact).path) else "about"
        picks.append((contact, role))
        used.add(contact)
    affiliate = _first(urls, AFFILIATE, used)
    not_affiliate = [u for u in urls if u != affiliate and not AFFILIATE.search(urlsplit(u).path)]
    for pattern in DEALER_PATTERNS:
        dealer = _first(not_affiliate, pattern, used)
        if dealer:
            picks.append((dealer, "dealer"))
            break
    if affiliate:
        picks.append((affiliate, "affiliate"))
    return picks[:max_pages]


def map_site(client, url: str, search: str, respect_robots: bool = True) -> tuple[list[str], int]:
    """-> (links, credits). Map costs 1 credit; a site where it finds nothing costs nothing.
    A failure falls back to the home page alone."""
    try:
        result = client.map(url, search=search, respect_robots=respect_robots, limit=200)
    except Exception as exc:  # noqa: BLE001 — one bad site must not stop the run
        print(f"  map failed for {url}: {exc}")
        return [], 0
    return [link.url for link in result.links], int(result.credits_used or 0)

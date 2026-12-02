"""Select suppliers with a rule you can re-run (Spidra guide step 4).

No hand-picking: never a flagged domain, domains found by more queries first,
and a cap per country hint. Hand overrides live in query_sets.toml
(pin_domains / block_domains) so they are re-run too, not lost."""

from __future__ import annotations

from collections import Counter

from .discover import Candidate, registrable_domain


def rank(c: Candidate):
    return (-len(c.queries), c.best_position, c.domain)


def propose_selection(
    candidates: list[Candidate],
    size: int,
    per_country: int,
    pins: list[str] | None = None,
    blocks: list[str] | None = None,
    pin_urls: dict[str, str] | None = None,
) -> list[tuple[Candidate, str]]:
    """-> [(candidate, reason)].

    pins are always taken (and do not count against `size`): hand-confirmed
    domains, or on refresh every supplier already in the dataset. blocks are
    never taken. Flagged candidates (listicles, articles) are never proposed."""
    pins = [registrable_domain(p) for p in (pins or [])]
    blocked = {registrable_domain(b) for b in (blocks or [])}
    by_domain = {c.domain: c for c in candidates}
    pin_urls = pin_urls or {}

    chosen: list[tuple[Candidate, str]] = []
    for domain in dict.fromkeys(pins):
        if domain in blocked:
            continue
        c = by_domain.get(domain) or Candidate(
            domain, pin_urls.get(domain, f"https://{domain}/"), "", queries=[]
        )
        found = f"found by {len(c.queries)} queries" if c.queries else "not in this search"
        chosen.append((c, f"pinned ({found})"))

    taken: Counter = Counter()
    picked = {c.domain for c, _ in chosen}
    new = 0
    for c in sorted((c for c in candidates if not c.flags), key=rank):
        if new >= size:
            break
        if c.domain in picked or c.domain in blocked:
            continue
        if taken[c.country_hint] >= per_country:
            continue
        taken[c.country_hint] += 1
        new += 1
        chosen.append((c, f"{len(c.queries)} queries, best position {c.best_position}"))
    return chosen

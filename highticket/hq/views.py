"""What the HQ pages show, as plain dicts (the web app sends them as JSON)."""

from __future__ import annotations

import json

from product_finder.score import score_all
from supplier_intel import store as supplier_store

from . import store

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _rows(db, sql, params=()):
    return [dict(r) for r in db.execute(sql, params)]


def _split(text) -> list[str]:
    return [x.strip() for x in str(text or "").replace("|", ";").split(";") if x.strip()]


def suppliers(db, kind: str = "supplier", text: str = "", query_set: str | None = None,
              model: str | None = None) -> list[dict]:
    """kind 'supplier': brands and makers. kind 'distributor': businesses that sell to
    stores (distributor, wholesaler, marketplace) plus retailers with a trade program."""
    found = supplier_store.search(db, text, query_set=query_set or None, limit=500)
    types = dict(db.execute("SELECT domain, business_type FROM suppliers"))
    trade = {r[0] for r in db.execute(
        "SELECT domain FROM research_notes WHERE field = 'dealer_program_text' "
        "AND lower(value) LIKE '%trade%'")}
    out = []
    for r in found:
        btype = (types.get(r["domain"]) or "unknown").lower()
        is_dist = btype in store.DISTRIBUTOR_TYPES or (btype == "retailer" and r["domain"] in trade)
        if (kind == "distributor") != is_dist:
            continue
        if model and (r["partner_model"] or "unknown") != model:
            continue
        out.append(r)
    domains = [r["domain"] for r in out]
    if not domains:
        return []
    marks = ",".join("?" * len(domains))
    terms = {r["domain"]: r for r in _rows(
        db, f"SELECT domain, dealer_margin_pct, map_policy FROM supplier_terms WHERE domain IN ({marks})",
        domains)}
    contacts = dict(db.execute(
        f"SELECT domain, count(*) FROM contacts WHERE domain IN ({marks}) GROUP BY domain", domains))
    stages = dict(db.execute(f"SELECT domain, stage FROM outreach WHERE domain IN ({marks})", domains))
    notes = {d: n for d, n in db.execute(
        f"SELECT domain, count(*) FROM research_notes WHERE domain IN ({marks}) GROUP BY domain",
        domains)}
    for r in out:
        t = terms.get(r["domain"], {})
        r.update({
            "business_type": types.get(r["domain"]) or "unknown",
            "margin_pct": t.get("dealer_margin_pct"), "map_policy": t.get("map_policy") or "unknown",
            "contacts": contacts.get(r["domain"], 0), "stage": stages.get(r["domain"]),
            "research_notes": notes.get(r["domain"], 0),
        })
    return sorted(out, key=lambda r: (r["partner_model"] not in ("dealer", "both"), r["name"] or r["domain"]))


def supplier(db, domain: str) -> dict | None:
    domain = store.clean_domain(domain)
    detail = supplier_store.supplier_detail(db, domain)
    if not detail:
        return None
    s = detail["supplier"]
    s["conflicts"] = json.loads(s.get("conflicts") or "[]")
    terms = db.execute("SELECT * FROM supplier_terms WHERE domain = ?", (domain,)).fetchone()
    name = (s.get("name") or "").lower()
    first = name.split()[0] if name else ""
    verifications = _rows(
        db, "SELECT v.*, p.name AS product FROM verifications v JOIN products p USING (product_id) "
        "WHERE lower(v.brand) = ? OR (? != '' AND lower(v.brand) LIKE ? || '%')", (name, first, first))
    sets = [x["query_set"] for x in detail["sets"]]
    products = _rows(
        db, f"SELECT product_id, name, typical_price_usd, price_low_usd, price_high_usd FROM products "
        f"WHERE query_set IN ({','.join('?' * len(sets)) or 'NULL'}) ORDER BY name", sets) if sets else []
    return detail | {
        "research": _rows(db, "SELECT field, value, source_url, noted_at FROM research_notes "
                              "WHERE domain = ? ORDER BY field", (domain,)),
        "terms": dict(terms) if terms else None,
        "contacts": _rows(db, "SELECT * FROM contacts WHERE domain = ? ORDER BY kind, id", (domain,)),
        "card": store.card(db, domain),
        "log": _rows(db, "SELECT * FROM outreach_log WHERE domain = ? ORDER BY id DESC LIMIT 50",
                     (domain,)),
        "verifications": verifications,
        "products": products,
    }


def _peaks(series: list, months: list) -> list[str]:
    """Calendar months at 85%+ of the busiest month, over the last 12 measured."""
    pairs = list(zip(months, series))[-12:]
    if not pairs or not max(v for _, v in pairs):
        return []
    top = max(v for _, v in pairs)
    out = []
    for ym, v in pairs:
        if v >= 0.85 * top:
            out.append(MONTHS[int(ym[5:7]) - 1] if len(ym) >= 7 else ym)
    return out


def products(db, thresholds: dict, now: str, niche: str | None = None) -> dict:
    """The product explorer: every product with its price range, demand, trend,
    seasonality, verdict and complementary products, grouped by niche."""
    results = score_all(db, thresholds, now)
    niches = sorted({(r["product"].get("category") or "other") for r in results})
    items = []
    for r in results:
        p = r["product"]
        if niche and (p.get("category") or "other") != niche:
            continue
        kws = _rows(db, "SELECT k.keyword, k.is_primary, d.monthly_volume, d.volume_low, d.volume_high, "
                        "d.series, d.months, d.source FROM product_keywords k LEFT JOIN keyword_demand d "
                        "ON d.keyword = k.keyword WHERE k.product_id = ? ORDER BY k.is_primary DESC, k.keyword",
                    (p["product_id"],))
        series, months = [], []
        for k in kws:
            k["series"], k["months"] = json.loads(k["series"] or "[]"), json.loads(k["months"] or "[]")
            if k["is_primary"]:
                series, months = k["series"], k["months"]
        items.append({
            "id": p["product_id"], "name": p["name"], "niche": p.get("category") or "other",
            "bucket": p.get("bucket"), "status": r["status"],
            "price": r["price_usd"], "price_low": p.get("price_low_usd"),
            "price_high": p.get("price_high_usd"), "price_source": p.get("price_source"),
            "demand": r["demand"], "demand_keyword": r["demand_keyword"], "trend_pct": r["trend_pct"],
            "seasonal": r["seasonal"], "peaks": _peaks(series, months), "series": series[-12:],
            "margin_pct": r["margin_pct"], "map": r["map_enforced"],
            "suppliers": r["suppliers"], "dealer_suppliers": r["dealer_suppliers"],
            "fails": r["fails"], "checks": r["checks"], "flags": r["flags"],
            "keywords": [{k2: k[k2] for k2 in ("keyword", "is_primary", "monthly_volume",
                                                "volume_low", "volume_high", "source")} for k in kws],
            "complementary": _split(p.get("complementary")), "brands": _split(p.get("top_brands")),
            "stores": _split(p.get("example_stores")), "store_names": _split(p.get("store_name_ideas")),
            "reason": p.get("reason_hot"), "notes": p.get("notes"), "query_set": p.get("query_set"),
        })
    return {"niches": niches, "products": items}


def board(db) -> dict:
    cards = _rows(
        db, "SELECT o.*, s.name, s.partner_model, s.business_type, t.dealer_margin_pct, "
            "(SELECT count(*) FROM contacts c WHERE c.domain = o.domain) AS contacts "
            "FROM outreach o JOIN suppliers s USING (domain) "
            "LEFT JOIN supplier_terms t USING (domain) ORDER BY o.stage, o.position")
    return {"stages": [{"key": k, "label": label, "cards": [c for c in cards if c["stage"] == k]}
                       for k, label in store.STAGES]}


def overview(db) -> dict:
    one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "suppliers": one("SELECT count(*) FROM suppliers WHERE COALESCE(status,'active') != 'blocked'"),
        "dealer_programs": one("SELECT count(*) FROM suppliers WHERE partner_model IN ('dealer','both') "
                               "AND COALESCE(status,'active') != 'blocked'"),
        "from_research": one("SELECT count(*) FROM suppliers WHERE origin = 'research'"),
        "products": one("SELECT count(*) FROM products"),
        "keywords_measured": one("SELECT count(*) FROM keyword_demand"),
        "terms_verified": one("SELECT count(*) FROM supplier_terms WHERE verified_by IS NOT NULL "
                               "AND dealer_margin_pct IS NOT NULL"),
        "terms_recorded": one("SELECT count(*) FROM supplier_terms"),
        "on_board": one("SELECT count(*) FROM outreach"),
        "query_sets": [r[0] for r in db.execute("SELECT DISTINCT query_set FROM supplier_sets ORDER BY 1")],
        "stages": [{"key": k, "label": label} for k, label in store.STAGES],
    }

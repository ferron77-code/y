"""Judge each product against Ferron's rules (settings.toml [thresholds]).

Every rule gives one of three answers: pass, fail, or "check" when the number
it needs is missing. A product is:
  go     every rule passes
  check  nothing fails, but something still needs a number (often margin or MAP,
         which only a dealer price list or quote can give)
  no     at least one rule fails
Nothing missing is ever filled in with a guess."""

from __future__ import annotations

import json

from supplier_intel import store as supplier_store

from . import store
from .demand import seasonality, trend_pct

STATUS_ORDER = {"go": 0, "check": 1, "no": 2}


def _money(x) -> str:
    return f"${x:,.0f}"


def _demand(db, keywords: list[str], measure: str):
    """-> (number or None, (low, high) or None, keyword it was measured on, series, months, missing)"""
    records = {k: store.demand_for(db, k) for k in keywords}
    missing = [k for k, r in records.items() if not r]
    primary = keywords[0] if keywords else None
    rec = records.get(primary) if primary else None
    if measure == "sum":
        exact = [r for r in records.values() if r and r["monthly_volume"] is not None]
        total = sum(r["monthly_volume"] for r in exact) if exact else None
        series = []
        if exact and all(len(r["series"]) == len(exact[0]["series"]) and r["series"] for r in exact):
            series = [sum(v) for v in zip(*(r["series"] for r in exact))]
        months = exact[0]["months"] if series else []
        return total, None, "all keywords", series, months, missing
    if not rec:
        return None, None, primary, [], [], missing
    rng = None
    if rec["monthly_volume"] is None and rec["volume_low"] is not None:
        rng = (rec["volume_low"], rec["volume_high"])
    return rec["monthly_volume"], rng, primary, rec["series"], rec["months"], missing


def suppliers_for(db, product: dict) -> list[dict]:
    """Suppliers in the Phase 1 dataset for this product: by its query set when it
    names one, otherwise by full-text match on the product's main keyword."""
    if product.get("query_set"):
        return supplier_store.search(db, "", query_set=product["query_set"], limit=200)
    kw = db.execute("SELECT keyword FROM product_keywords WHERE product_id = ? AND is_primary = 1",
                    (product["product_id"],)).fetchone()
    text = kw[0] if kw else product.get("name") or ""
    return supplier_store.search(db, text, limit=200)


def score_product(db, product: dict, th: dict) -> dict:
    pid = product["product_id"]
    fails, checks, flags = [], [], []
    keywords = [r[0] for r in db.execute(
        "SELECT keyword FROM product_keywords WHERE product_id = ? ORDER BY is_primary DESC, keyword",
        (pid,))]
    v = db.execute("SELECT * FROM verifications WHERE product_id = ?", (pid,)).fetchone()
    v = dict(v) if v else {}

    # 1. price first: anything at the floor or above is high-ticket
    floor = th.get("price_floor_usd", 1000)
    price = v.get("retail_price_usd") or product.get("typical_price_usd")
    if price is None and product.get("price_low_usd") and product.get("price_high_usd"):
        price = (product["price_low_usd"] + product["price_high_usd"]) / 2
    if price is None:
        checks.append("retail price unknown")
    elif price < floor:
        fails.append(f"price {_money(price)} is under the {_money(floor)} floor")
    if price is not None and not v.get("retail_price_usd") and not product.get("price_source"):
        checks.append("retail price has no source link")

    # 2. search demand
    need = th.get("search_demand_min_monthly", 30000)
    demand, rng, measured_on, series, months, missing = _demand(
        db, keywords, th.get("demand_measure", "primary"))
    if not keywords:
        checks.append("no keywords to measure demand")
    elif demand is None and rng is None:
        checks.append(f"no search data for '{measured_on}' (import a Keyword Planner export)")
    elif rng:
        lo, hi = rng
        if hi < need:
            fails.append(f"'{measured_on}' searches {lo:,.0f}–{hi:,.0f}/mo, under {need:,.0f}")
        elif lo < need:
            checks.append(f"'{measured_on}' shows only a range ({lo:,.0f}–{hi:,.0f}/mo); "
                          f"need the exact number vs {need:,.0f}")
    elif demand < need:
        fails.append(f"demand {demand:,.0f}/mo is under {need:,.0f}")
    if missing and len(missing) < len(keywords):
        flags.append(f"no data yet for {len(missing)} other keyword(s)")

    # 3. trend: flat to rising
    t = trend_pct(series) if series else None
    tol = th.get("trend_fall_tolerance_pct", 10)
    if t is None:
        if keywords and (demand is not None or rng):
            checks.append("trend unknown (export needs monthly search columns)")
    elif th.get("trend_must_not_fall", True) and t < -tol:
        fails.append(f"searches falling {t:+.0f}% year on year")

    # 4. seasonality: a flag, not a fail
    seasonal, peaks = seasonality(series, months, th.get("seasonality_peak_to_trough", 2.0)) if series else (None, [])
    if seasonal:
        flags.append("seasonal" + (f", peaks {'/'.join(peaks)}" if peaks else ""))

    # 5. margin: from a dealer price list or quote, entered by a person
    min_margin = th.get("margin_min_pct", 20)
    margin = v.get("margin_pct")
    if margin is None and v.get("dealer_cost_usd") and v.get("retail_price_usd"):
        margin = round((v["retail_price_usd"] - v["dealer_cost_usd"]) / v["retail_price_usd"] * 100, 1)
    if margin is None:
        checks.append("margin not verified (needs dealer cost from the brand)")
    elif margin < min_margin:
        fails.append(f"margin {margin:.0f}% is under {min_margin}%")

    # 6. MAP enforcement: a hard requirement
    map_status = (v.get("map_enforced") or "unknown").strip().lower()
    if th.get("map_enforcement_required", True):
        if map_status in ("no", "n", "false"):
            fails.append("brand does not enforce MAP")
        elif map_status not in ("yes", "y", "true"):
            checks.append("MAP enforcement not confirmed")

    # 7. suppliers already in the dataset
    sups = suppliers_for(db, product)
    makers = [s for s in sups if s.get("business_type") != "retailer"]
    dealers = [s for s in makers if s.get("partner_model") in ("dealer", "both")]
    if not makers:
        checks.append("no suppliers in your dataset yet (add a query set and run it)")

    status = "no" if fails else ("check" if checks else "go")
    return {
        "product_id": pid, "status": status, "fails": fails, "checks": checks, "flags": flags,
        "price_usd": price, "demand": demand if demand is not None else (rng[0] if rng else None),
        "demand_keyword": measured_on, "trend_pct": t, "seasonal": seasonal,
        "peak_months": "/".join(peaks), "margin_pct": margin, "map_enforced": map_status,
        "suppliers": len(makers), "dealer_suppliers": len(dealers),
        "supplier_domains": [s["domain"] for s in dealers] + [s["domain"] for s in makers if s not in dealers],
    }


def score_all(db, th: dict, now: str) -> list[dict]:
    products = [dict(r) for r in db.execute("SELECT * FROM products")]
    results = [score_product(db, p, th) for p in products]
    for r in results:
        supplier_store.put(db, "product_scores", {
            **{k: r[k] for k in ("product_id", "status", "price_usd", "demand", "demand_keyword",
                                 "trend_pct", "peak_months", "margin_pct", "map_enforced",
                                 "suppliers", "dealer_suppliers")},
            "fails": json.dumps(r["fails"]), "checks": json.dumps(r["checks"]),
            "flags": json.dumps(r["flags"]), "seasonal": None if r["seasonal"] is None else int(r["seasonal"]),
            "supplier_domains": json.dumps(r["supplier_domains"]), "scored_at": now,
        })
    db.commit()
    by_id = {p["product_id"]: p for p in products}
    for r in results:
        r["product"] = by_id[r["product_id"]]
    return sorted(results, key=lambda r: (STATUS_ORDER[r["status"]], -(r["demand"] or 0), r["product_id"]))

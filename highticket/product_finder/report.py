"""The scorecard: a CSV for spreadsheets and a one-page HTML file to read."""

from __future__ import annotations

import csv
import html
from pathlib import Path

COLUMNS = ("status", "product", "category", "bucket", "price_usd", "demand", "demand_keyword",
           "trend_pct", "seasonal", "margin_pct", "map_enforced", "dealer_suppliers", "suppliers",
           "fails", "still_needed", "notes", "top_brands", "price_source")


def flat(r: dict) -> dict:
    p = r["product"]
    return {
        "status": r["status"], "product": p["name"], "category": p.get("category"),
        "bucket": p.get("bucket"), "price_usd": r["price_usd"], "demand": r["demand"],
        "demand_keyword": r["demand_keyword"], "trend_pct": r["trend_pct"],
        "seasonal": {True: "yes", False: "no"}.get(r["seasonal"], "unknown"),
        "margin_pct": r["margin_pct"], "map_enforced": r["map_enforced"],
        "dealer_suppliers": r["dealer_suppliers"], "suppliers": r["suppliers"],
        "fails": "; ".join(r["fails"]), "still_needed": "; ".join(r["checks"]),
        "notes": "; ".join(r["flags"]), "top_brands": p.get("top_brands"),
        "price_source": p.get("price_source"),
    }


def write_csv(results: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(flat(r) for r in results)
    return path


def _fmt(v, kind=""):
    if v is None or v == "":
        return '<span class="muted">—</span>'
    if kind == "money":
        return f"${v:,.0f}"
    if kind == "num":
        return f"{v:,.0f}"
    if kind == "pct":
        return f"{v:+.0f}%" if kind == "pct" else f"{v:.0f}%"
    return html.escape(str(v))


def write_html(results: list[dict], path: Path, thresholds: dict, generated: str) -> Path:
    counts = {s: sum(r["status"] == s for r in results) for s in ("go", "check", "no")}
    rows = []
    for r in results:
        p = r["product"]
        why = "".join(f'<li class="fail">{html.escape(x)}</li>' for x in r["fails"])
        why += "".join(f'<li class="check">{html.escape(x)}</li>' for x in r["checks"])
        why += "".join(f'<li class="flag">{html.escape(x)}</li>' for x in r["flags"])
        src = p.get("price_source")
        price = _fmt(r["price_usd"], "money")
        if src and src.startswith("http"):
            price = f'<a href="{html.escape(src)}">{price}</a>'
        margin = "—" if r["margin_pct"] is None else f'{r["margin_pct"]:.0f}%'
        rows.append(f"""<tr>
<td><span class="pill {r['status']}">{r['status']}</span></td>
<td><strong>{html.escape(p['name'])}</strong><div class="muted">{html.escape(p.get('category') or '')}{' · ' + html.escape(p['bucket']) if p.get('bucket') else ''}</div></td>
<td class="n">{price}</td>
<td class="n">{_fmt(r['demand'], 'num')}<div class="muted">{html.escape(r['demand_keyword'] or '')}</div></td>
<td class="n">{_fmt(r['trend_pct'], 'pct')}</td>
<td class="n">{margin}</td>
<td>{html.escape(r['map_enforced'] or 'unknown')}</td>
<td class="n">{r['dealer_suppliers']} / {r['suppliers']}</td>
<td><ul>{why}</ul></td></tr>""")
    th = thresholds
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Product Scorecard</title>
<style>
:root {{ --bg:#fafaf8; --fg:#1c1c1a; --muted:#6b6b66; --line:#e3e2dc; --card:#fff;
  --go:#1f7a3f; --go-bg:#e3f3e8; --check:#8a5a00; --check-bg:#fbf0d9; --no:#a32020; --no-bg:#fbe3e3; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#161614; --fg:#ecebe6; --muted:#9d9c95;
  --line:#2e2e2a; --card:#1e1e1b; --go:#7fd39a; --go-bg:#173323; --check:#f0c46a; --check-bg:#3a2e12;
  --no:#f39a9a; --no-bg:#3d1a1a; }} }}
body {{ margin:0; background:var(--bg); color:var(--fg); font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif; }}
main {{ max-width:1200px; margin:0 auto; padding:24px 16px 48px; }}
h1 {{ font-size:22px; margin:0 0 4px; }} .muted {{ color:var(--muted); font-size:13px; }}
.rules {{ display:flex; flex-wrap:wrap; gap:8px; margin:16px 0; }}
.rules span {{ background:var(--card); border:1px solid var(--line); border-radius:6px; padding:4px 10px; font-size:13px; }}
.wrap {{ overflow-x:auto; background:var(--card); border:1px solid var(--line); border-radius:8px; }}
table {{ border-collapse:collapse; width:100%; min-width:900px; }}
th, td {{ text-align:left; vertical-align:top; padding:10px 12px; border-bottom:1px solid var(--line); }}
th {{ font-size:12px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); }}
td.n {{ text-align:right; white-space:nowrap; }} ul {{ margin:0; padding-left:16px; font-size:13px; }}
li.fail {{ color:var(--no); }} li.check {{ color:var(--check); }} li.flag {{ color:var(--muted); }}
.pill {{ font-size:12px; font-weight:600; padding:2px 8px; border-radius:999px; text-transform:uppercase; }}
.go {{ color:var(--go); background:var(--go-bg); }} .check {{ color:var(--check); background:var(--check-bg); }}
.no {{ color:var(--no); background:var(--no-bg); }} a {{ color:inherit; }}
</style></head><body><main>
<h1>Product scorecard</h1>
<div class="muted">Generated {html.escape(generated)} · {counts['go']} go · {counts['check']} need a number · {counts['no']} fail</div>
<div class="rules"><span>Price ≥ ${th.get('price_floor_usd', 1000):,}</span>
<span>Searches ≥ {th.get('search_demand_min_monthly', 30000):,}/mo</span>
<span>Margin ≥ {th.get('margin_min_pct', 20)}%</span>
<span>MAP enforced: {'required' if th.get('map_enforcement_required', True) else 'optional'}</span>
<span>Trend not falling more than {th.get('trend_fall_tolerance_pct', 10)}%</span>
<span>Seasonal if peak &gt; {th.get('seasonality_peak_to_trough', 2.0)}× trough (flag only)</span></div>
<div class="wrap"><table><thead><tr><th>Status</th><th>Product</th><th>Price</th><th>Searches/mo</th>
<th>Trend</th><th>Margin</th><th>MAP</th><th>Dealers / suppliers</th><th>Why · still needed · notes</th></tr></thead>
<tbody>{''.join(rows) or '<tr><td colspan="9">No products yet.</td></tr>'}</tbody></table></div>
<p class="muted">Price, margin and MAP are only counted when a source or a person supplied them. Search numbers come from your keyword export. Nothing is estimated.</p>
</main></body></html>"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(page, encoding="utf-8")
    return path

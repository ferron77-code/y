"""Command line: python -m product_finder <command>

  import-ideas <file>        products from the research prompt's CSV (or the saved chat answer)
  keywords [--missing]       the keywords to paste into Keyword Planner; writes data/keywords.txt
  import-demand <file>...    Keyword Planner / Semrush / CSV keyword exports
  import-verify <file>       margin and MAP from a dealer price list or quote
  score                      judge every product against settings.toml [thresholds]
  report                     score, then write data/exports/product-scorecard.{html,csv}
  show <product>             one product: its numbers and every reason
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from supplier_intel.config import ROOT, load_settings

from . import store
from .demand import parse_export
from .ideas import import_ideas, import_verifications
from .report import write_csv, write_html
from .score import score_all


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _table(results):
    print(f"{'status':6}  {'product':38}  {'price':>9}  {'searches':>9}  {'margin':>6}  {'MAP':7}  dealers")
    for r in results:
        p = r["product"]
        price = f"${r['price_usd']:,.0f}" if r["price_usd"] else "—"
        demand = f"{r['demand']:,.0f}" if r["demand"] is not None else "—"
        margin = f"{r['margin_pct']:.0f}%" if r["margin_pct"] is not None else "—"
        print(f"{r['status']:6}  {p['name'][:38]:38}  {price:>9}  {demand:>9}  {margin:>6}  "
              f"{r['map_enforced'][:7]:7}  {r['dealer_suppliers']}/{r['suppliers']}")
        for reason in r["fails"]:
            print(f"        x {reason}")
        for reason in r["checks"]:
            print(f"        ? {reason}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="product_finder", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--settings", type=Path)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("import-ideas"); a.add_argument("file", type=Path)
    k = sub.add_parser("keywords"); k.add_argument("--missing", action="store_true")
    d = sub.add_parser("import-demand"); d.add_argument("files", type=Path, nargs="+")
    d.add_argument("--source", help="label for where the numbers came from (default: guessed)")
    v = sub.add_parser("import-verify"); v.add_argument("file", type=Path)
    sub.add_parser("score")
    r = sub.add_parser("report"); r.add_argument("--out", type=Path, default=ROOT / "data/exports/product-scorecard")
    s = sub.add_parser("show"); s.add_argument("product")
    args = p.parse_args(argv)

    settings = load_settings(args.settings)
    db = store.open_db(settings.db_path)

    if args.cmd == "import-ideas":
        ids = import_ideas(db, args.file, now())
        print(f"imported {len(ids)} products")
        missing = [pid for pid in ids if not db.execute(
            "SELECT 1 FROM product_keywords WHERE product_id = ?", (pid,)).fetchone()]
        if missing:
            print(f"  no keywords for: {', '.join(missing)}")

    elif args.cmd == "keywords":
        rows = db.execute(
            "SELECT DISTINCT k.keyword FROM product_keywords k LEFT JOIN keyword_demand d "
            "ON d.keyword = k.keyword " + ("WHERE d.keyword IS NULL " if args.missing else "")
            + "ORDER BY k.keyword").fetchall()
        words = [r[0] for r in rows]
        out = settings.db_path.parent / "keywords.txt"
        out.write_text("\n".join(words) + "\n", encoding="utf-8")
        print("\n".join(words))
        print(f"\n{len(words)} keywords -> {out}")

    elif args.cmd == "import-demand":
        total = 0
        for f in args.files:
            recs = parse_export(f)
            source = args.source or ("keyword_planner" if any(r["months"] for r in recs) else "csv")
            for rec in recs:
                store.put_demand(db, rec, now(), source, f.name)
            total += len(recs)
            ranges = sum(1 for r in recs if r["monthly_volume"] is None and r["volume_low"] is not None)
            print(f"{f.name}: {len(recs)} keywords ({source})"
                  + (f", {ranges} as ranges only" if ranges else ""))
        db.commit()

    elif args.cmd == "import-verify":
        n, unknown = import_verifications(db, args.file, now())
        print(f"stored {n} verifications")
        if unknown:
            print(f"  not matched to a product: {', '.join(unknown)}")

    elif args.cmd in ("score", "report"):
        results = score_all(db, settings.thresholds, now())
        _table(results)
        if args.cmd == "report":
            stamp = now()
            h = write_html(results, args.out.with_suffix(".html"), settings.thresholds, stamp)
            c = write_csv(results, args.out.with_suffix(".csv"))
            print(f"\nwrote {h}\nwrote {c}")

    elif args.cmd == "show":
        pid = store.slug(args.product)
        prod = db.execute("SELECT * FROM products WHERE product_id = ?", (pid,)).fetchone()
        if not prod:
            raise SystemExit(f"no product {args.product!r}")
        out = {"product": dict(prod),
               "keywords": [dict(r) for r in db.execute(
                   "SELECT k.keyword, k.is_primary, d.monthly_volume, d.volume_low, d.volume_high, d.source "
                   "FROM product_keywords k LEFT JOIN keyword_demand d ON d.keyword = k.keyword "
                   "WHERE k.product_id = ?", (pid,))],
               "verification": dict(r) if (r := db.execute(
                   "SELECT * FROM verifications WHERE product_id = ?", (pid,)).fetchone()) else None,
               "score": dict(r) if (r := db.execute(
                   "SELECT * FROM product_scores WHERE product_id = ?", (pid,)).fetchone()) else None}
        print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0

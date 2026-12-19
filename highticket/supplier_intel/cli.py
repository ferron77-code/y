"""Command line: python -m supplier_intel <command>

  sets                         list query sets (categories) and whether they are on
  estimate <set> [--refresh]   worst-case Spidra credits for a run, spends nothing
  run <set> [--resume RUN_ID]  first build of one query set
  refresh [<set> | --all]      re-check stored suppliers and add a few new ones
  search [words] [--country US] [--min-price 1000] [--set saunas]
  show <domain>                one supplier, every field with its source page
  import-review <worksheet.csv>  store a person's verdicts from a filled worksheet
  export <out.csv>             every supplier, flat, for a spreadsheet
  runs                         past runs and what they cost
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

from . import store
from .config import load_env_file, load_settings
from .pipeline import estimate, run_query_set, utc_now


def _client():
    load_env_file()
    if not os.environ.get("SPIDRA_API_KEY"):
        raise SystemExit(
            "SPIDRA_API_KEY is not set. Put it in highticket/.env (see .env.example) "
            "or in your environment. Never put it in code."
        )
    from spidra import Spidra  # imported late so offline commands work without the key

    return Spidra()


def _cell(value) -> str:
    return "" if value is None else str(value)


def _print_rows(rows: list[dict], cols: list[str]) -> None:
    if not rows:
        print("(nothing)")
        return
    widths = {c: min(40, max(len(c), *(len(_cell(r.get(c))) for r in rows))) for c in cols}
    print("  ".join(c.ljust(widths[c]) for c in cols))
    for r in rows:
        print("  ".join(_cell(r.get(c))[: widths[c]].ljust(widths[c]) for c in cols))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="supplier_intel", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--settings", type=Path, help="settings.toml to use")
    p.add_argument("--query-sets", type=Path, help="query_sets.toml to use")
    p.add_argument("--wait", type=float, metavar="SECONDS",
                   help="how long to wait on each Spidra batch (default: settings.toml)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sets")
    e = sub.add_parser("estimate"); e.add_argument("set"); e.add_argument("--refresh", action="store_true")
    r = sub.add_parser("run"); r.add_argument("set"); r.add_argument("--resume", metavar="RUN_ID")
    f = sub.add_parser("refresh"); f.add_argument("set", nargs="?"); f.add_argument("--all", action="store_true")
    s = sub.add_parser("search"); s.add_argument("words", nargs="*")
    s.add_argument("--country"); s.add_argument("--set", dest="query_set")
    s.add_argument("--min-price", type=float, help="price floor in USD (default: settings price_floor_usd)")
    s.add_argument("--any-price", action="store_true", help="ignore the price floor")
    s.add_argument("--limit", type=int, default=20)
    sh = sub.add_parser("show"); sh.add_argument("domain")
    ir = sub.add_parser("import-review"); ir.add_argument("csv", type=Path)
    ex = sub.add_parser("export"); ex.add_argument("out", type=Path)
    sub.add_parser("runs")
    args = p.parse_args(argv)

    settings = load_settings(args.settings, args.query_sets)
    if args.wait is not None:
        settings.batch_timeout = args.wait
    db = store.open_db(settings.db_path)
    store.apply_blocks(db, settings.query_sets.values())

    if args.cmd == "sets":
        rows = [{
            "set": qs.name, "on": "yes" if qs.enabled else "no", "category": qs.category,
            "band": f"${qs.price_band_low:,.0f}-${qs.price_band_high:,.0f}" if qs.price_band_low else "",
            "queries": len(qs.queries),
            "stored": len(store.rows_for_set(db, qs.name)),
        } for qs in settings.query_sets.values()]
        _print_rows(rows, ["set", "on", "category", "band", "queries", "stored"])

    elif args.cmd == "estimate":
        qs = settings.query_set(args.set)
        known = len(store.rows_for_set(db, qs.name, scraped_only=True)) if args.refresh else 0
        print(json.dumps(estimate(settings, qs, known, args.refresh), indent=2))

    elif args.cmd == "run":
        qs = settings.query_set(args.set)
        summary = run_query_set(_client(), settings, qs, db, run_id=args.resume)
        print(json.dumps({k: summary[k] for k in ("saved", "credits", "seed_brands_found")}, indent=2))

    elif args.cmd == "refresh":
        if args.all:
            targets = [qs for qs in settings.query_sets.values() if qs.enabled]
        elif args.set:
            targets = [settings.query_set(args.set)]
        else:
            raise SystemExit("refresh needs a query set name or --all")
        client = _client()
        for qs in targets:
            try:
                summary = run_query_set(client, settings, qs, db, refresh=True)
                d = summary["diff"]
                print(f"  added {len(d['added'])}, changed {len(d['changed'])} fields, "
                      f"unreachable {len(d['unreachable'])}, "
                      f"no longer in search {len(d['no_longer_in_search'])}")
            except Exception as exc:  # noqa: BLE001 — one failed set must not stop the rest
                print(f"[{qs.name}] refresh failed: {exc}", file=sys.stderr)

    elif args.cmd == "search":
        floor = None if args.any_price else (
            args.min_price if args.min_price is not None else settings.thresholds.get("price_floor_usd"))
        rows = store.search(db, " ".join(args.words), args.country, floor, args.query_set, args.limit)
        _print_rows(rows, ["domain", "name", "business_type", "partner_model", "city", "region",
                           "country_code", "sets"])

    elif args.cmd == "show":
        detail = store.supplier_detail(db, args.domain)
        if not detail:
            raise SystemExit(f"{args.domain} is not in the dataset")
        print(json.dumps(detail, indent=2, ensure_ascii=False))

    elif args.cmd == "import-review":
        with args.csv.open(encoding="utf-8") as fh:
            n = store.import_reviews(db, list(csv.DictReader(fh)), utc_now())
        print(f"stored {n} verdicts")

    elif args.cmd == "export":
        rows = [dict(r) for r in db.execute(
            "SELECT s.*, (SELECT group_concat(query_set, '; ') FROM supplier_sets m "
            "WHERE m.domain = s.domain) AS query_sets, "
            "(SELECT max(price_band_high) FROM supplier_sets m WHERE m.domain = s.domain) "
            "AS price_band_high FROM suppliers s ORDER BY s.domain")]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", newline="", encoding="utf-8") as fh:
            if rows:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                w.writerows(rows)
        print(f"wrote {len(rows)} suppliers to {args.out}")

    elif args.cmd == "runs":
        rows = [dict(r) for r in db.execute(
            "SELECT run_id, mode, saved, credits_search + credits_map + credits_extract + "
            "credits_text AS credits, finished_at FROM runs ORDER BY started_at DESC LIMIT 30")]
        _print_rows(rows, ["run_id", "mode", "saved", "credits", "finished_at"])

    return 0

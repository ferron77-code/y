"""search -> dedupe -> select -> map -> scrape -> verify -> SQLite, then refresh.

Every stage writes its output to the run folder (data/runs/<run_id>/). If a run
stops part-way (network, timeout, out of credits), running it again with
--resume <run_id> reuses the finished stages instead of paying for them twice.
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import store
from .config import QuerySet, Settings
from .discover import Candidate, collect, search_credits, search_rows, seed_brand_report
from .extract import PageResult, build_pages, extract_pages
from .ground import ground_record, page_texts, worksheet_rows, write_worksheet
from .merge import merge_supplier, to_row
from .pages import map_site, pick_pages
from .select_suppliers import propose_selection


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Stages:
    """Each stage's result is saved as JSON; a resumed run loads it instead of re-running."""

    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.dir.mkdir(parents=True, exist_ok=True)

    def get(self, name: str, compute):
        path = self.dir / f"{name}.json"
        if path.exists():
            print(f"  {name}: reusing saved stage")
            return json.loads(path.read_text(encoding="utf-8"))
        value = compute()
        path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        return value


def estimate(settings: Settings, qs: QuerySet, known: int = 0, refresh: bool = False) -> dict:
    """Worst-case credits for one run (Spidra pricing per the guide: 1 per 10 search
    results, 1 per Map, 2 per extracted page, 1 per page text)."""
    suppliers = known + (settings.new_per_refresh if refresh else settings.selection_size_for(qs))
    pages = suppliers * settings.max_pages_per_supplier
    parts = {
        "search": len(qs.queries) * math.ceil(settings.search_limit / 10),
        "map": suppliers,
        "extract": pages * 2,
        "page_text": pages,
    }
    return parts | {"total_max": sum(parts.values()), "suppliers": suppliers, "pages": pages}


def _check_budget(client, stages: Stages, pages: int) -> None:
    """Stop before extraction if the account cannot pay for it (2 credits per page to
    extract, 1 per page text). Earlier stages are saved, so --resume continues later."""
    already_queued = (stages.dir / "extract.json").exists() or any(stages.dir.glob("extract.batch-*.json"))
    if already_queued or not hasattr(client, "account"):
        return  # those pages are already at Spidra and paid for
    try:
        remaining = client.account().credits.remaining
    except Exception:  # noqa: BLE001 — no balance available: carry on
        return
    if remaining is not None and remaining < pages * 3:
        raise SystemExit(
            f"Stopped before reading pages: {pages} pages need up to {pages * 3} credits, "
            f"{remaining} left. Add credits, then run again with --resume {stages.dir.name}"
        )


def run_query_set(client, settings: Settings, qs: QuerySet, db, *, refresh: bool = False,
                  run_id: str | None = None, poll: float = 5) -> dict:
    """One full pass over one query set. On refresh, every supplier already stored for
    this set is re-checked, plus up to `new_per_refresh` newly found ones."""
    started = utc_now()
    run_id = run_id or f"{started.replace(':', '').replace('-', '')[:15]}-{qs.name}"
    stages = Stages(settings.runs_dir / run_id)
    mode = "refresh" if refresh else "run"
    print(f"[{qs.name}] {mode} {run_id}")

    before = store.rows_for_set(db, qs.name, scraped_only=True)
    known = sorted(before) if refresh else []

    # 1. search with the whole query set
    rows = stages.get("search", lambda: search_rows(
        client, qs, settings.exclude_for(qs), settings.search_limit))
    print(f"  search: {len(rows)} results")

    # 2. one candidate per domain
    candidates = [Candidate(**c) for c in stages.get(
        "candidates", lambda: [asdict(c) for c in collect(rows)])]
    flagged = sum(1 for c in candidates if c.flags)
    print(f"  candidates: {len(candidates)} domains ({flagged} flagged as not a supplier page)")

    # 3. select by rule
    size = settings.new_per_refresh if refresh else settings.selection_size_for(qs)
    pins = [*qs.pin_domains, *known]

    def _select():
        chosen = propose_selection(
            candidates, size, settings.max_per_country_for(qs), pins=pins,
            blocks=qs.block_domains, pin_urls=store.home_urls(db, known),
        )
        return [{"candidate": asdict(c), "reason": why} for c, why in chosen]

    selection = stages.get("selection", _select)
    chosen = [(Candidate(**s["candidate"]), s["reason"]) for s in selection]
    print(f"  selected: {len(chosen)} suppliers")

    # 4. map each site, pick its pages
    def _plan():
        plan, credits = {}, 0
        for c, _ in chosen:
            links, spent = map_site(client, c.url, settings.map_search, settings.respect_robots)
            credits += spent
            plan[c.domain] = pick_pages(c.url, links, settings.max_pages_per_supplier)
        return {"plan": plan, "credits": credits}

    planned = stages.get("plan", _plan)
    plan = {d: [tuple(p) for p in picks] for d, picks in planned["plan"].items()}
    urls = [url for picks in plan.values() for url, _ in picks]
    print(f"  pages to read: {len(urls)}")
    _check_budget(client, stages, len(urls))

    # 5. extract every page with the one schema
    def _extract():
        results, warnings = extract_pages(client, urls, settings.batch_timeout, poll, stages.dir)
        return {"results": [asdict(r) for r in results], "schema_warnings": warnings}

    extracted = stages.get("extract", _extract)
    results = [PageResult(**r) for r in extracted["results"]]
    pages = build_pages(plan, results)

    # 6. the same pages as text, to check every value against its page
    texts = stages.get("texts", lambda: page_texts(
        client, urls, settings.batch_timeout, poll, stages.dir))

    # 7. merge, verify, store
    now = utc_now()
    records, saved, unreachable = [], 0, []
    by_domain = {c.domain: c for c, _ in chosen}
    for domain, domain_pages in pages.items():
        own = [p for p in domain_pages if p["content"]
               and p["content"].get("page_type") == "supplier_own_site"]
        if not own:
            reasons = [p["problem"] or p["content"].get("page_type") for p in domain_pages]
            print(f"  set aside {domain}: {reasons}")
            if domain in before:
                store.mark_unreachable(db, domain)
                unreachable.append(domain)
            continue
        record = ground_record(merge_supplier(domain, own), texts)
        records.append(record)
        store.save_supplier(db, to_row(record), record, domain_pages, now)
        store.link_set(db, domain, qs, by_domain[domain], now)
        saved += 1
    db.commit()

    # 8. what a person should check, and what changed
    sheet = write_worksheet(worksheet_rows(records), stages.dir / "worksheet.csv")
    after = store.rows_for_set(db, qs.name, scraped_only=True)
    diff = store.diff_runs(before, {d: r for d, r in after.items() if d in {x["domain"] for x in records}})
    diff["unreachable"] = unreachable
    diff["no_longer_in_search"] = sorted(d for d in known if not by_domain.get(d) or not by_domain[d].queries)
    seeds = seed_brand_report(candidates, qs.seed_brands)

    credits = {
        "search": search_credits(rows),
        "map": planned["credits"],
        "extract": sum(r.credits for r in results),
        "page_text": len(texts),  # 1 per page text returned
    }
    summary = {
        "run_id": run_id, "query_set": qs.name, "mode": mode, "results": len(rows),
        "candidates": len(candidates), "selected": len(chosen), "saved": saved,
        "credits": credits | {"total": sum(credits.values())},
        "schema_warnings": extracted.get("schema_warnings") or [],
        "seed_brands_found": seeds, "diff": diff, "worksheet": str(sheet),
    }
    (stages.dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    store.put(db, "runs", {
        "run_id": run_id, "query_set": qs.name, "mode": mode, "started_at": started,
        "finished_at": utc_now(), "results": len(rows), "candidates": len(candidates),
        "selected": len(chosen), "saved": saved, "credits_search": credits["search"],
        "credits_map": credits["map"], "credits_extract": credits["extract"],
        "credits_text": credits["page_text"], "run_dir": str(stages.dir),
        "summary": json.dumps(summary),
    })
    db.commit()
    print(f"  saved: {saved} suppliers; credits used ~{summary['credits']['total']}")
    print(f"  review worksheet: {sheet}")
    return summary

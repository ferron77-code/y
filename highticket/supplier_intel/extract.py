"""Extract one record per page with one schema (Spidra guide steps 1 and 5b).

The record is fixed BEFORE searching. Every text field comes back as the page
says it, or null — never a guess. Deliberately left out: certifications, prices,
minimum orders, MAP and margin (they change fast and belong to a human check,
Phase 3), and any person's name, email or phone number."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

# Text fields: each one is checked against its source page later.
FIELDS = {
    "company_name": "The company that owns this website",
    "offering": "What the company makes or sells, in one sentence, in the page's own words",
    "address_text": "The company's postal address exactly as written on the page",
    "city": "City, as written",
    "region": "Region, state or province, as written",
    "country": "Country, as written",
    "dealer_program_text": (
        "What this page says about becoming a dealer, authorized retailer, reseller or "
        "wholesale partner, quoted in the page's own words. null if it says nothing about it"
    ),
    "affiliate_program_text": (
        "What this page says about an affiliate, referral or ambassador program (a commission "
        "for sending customers to the company), quoted in the page's own words, including any "
        "commission rate the page states. null if it says nothing about it"
    ),
}

# Classifications and lists: not text quotes, so not grounded word-for-word.
EXTRA = {
    "page_type": {
        "type": "string",
        "description": "supplier_own_site, directory_or_marketplace, article_or_listicle or other",
    },
    "business_type": {
        "type": "string",
        "description": (
            "manufacturer (makes the products), distributor (wholesales other brands), "
            "retailer (sells other brands to consumers) or unknown, judged only from this page"
        ),
    },
    "product_categories": {
        "type": "array",
        "items": {"type": "string"},
        "description": "Up to 6 product types the page names",
    },
}

SCHEMA = {
    "type": "object",
    "properties": {
        **{n: {"type": ["string", "null"], "description": d} for n, d in FIELDS.items()},
        **EXTRA,
    },
}

PROMPT = (
    "Describe the company that owns this website, using only what this page says. "
    "If the page does not say, use null. Do not work out a country from a language, "
    "a domain name or a phone number. Do not include any person's name, email address "
    "or phone number."
)

PAGE_TYPES = {"supplier_own_site", "directory_or_marketplace", "article_or_listicle", "other"}
BUSINESS_TYPES = {"manufacturer", "distributor", "retailer", "unknown"}
BATCH_MAX = 50


def _done(response) -> bool:
    return response.completed_count + response.failed_count >= response.total_urls


def _wait(client, batch_id: str, deadline: float, poll: float):
    response = client.get_batch_scrape(batch_id)
    while not _done(response) and time.monotonic() < deadline:
        time.sleep(poll)
        response = client.get_batch_scrape(batch_id)
    return response


def run_batch(client, urls: list[str], timeout: float = 900, poll: float = 5, *,
              state: Path | None = None, partial_ok: bool = False, retry_failed: bool = True,
              **options):
    """-> (response, schema warnings). Starts the batch, then polls until every item is done.

    state: a file that remembers the batch id, so a resumed run keeps polling the
    batch Spidra already has instead of submitting (and paying for) it again.
    retry_failed: items that failed are re-run once (failed items are not charged).
    partial_ok: at the timeout, return what has finished instead of raising; items
    still running come back with status 'running' and are treated as missing."""
    if state and state.exists():
        saved = json.loads(state.read_text(encoding="utf-8"))
        batch_id, warnings = saved["batch_id"], saved.get("schema_warnings")
        print(f"  picking up batch {batch_id} already at Spidra")
    else:
        queued = client.start_batch_scrape(urls, **options)
        batch_id, warnings = queued.batch_id, getattr(queued, "schema_warnings", None)
        if state:
            state.write_text(json.dumps({"batch_id": batch_id, "schema_warnings": warnings}))
    deadline = time.monotonic() + timeout
    response = _wait(client, batch_id, deadline, poll)
    if _done(response) and response.failed_count and retry_failed:
        retry = getattr(client, "retry_batch_scrape", None)
        if retry:
            try:
                if retry(batch_id):
                    print(f"  retrying {response.failed_count} failed pages once")
                    time.sleep(poll)
                    response = _wait(client, batch_id, deadline, poll)
            except Exception as exc:  # noqa: BLE001 — a refused retry keeps the first result
                print(f"  retry not possible: {exc}")
    if _done(response) or partial_ok:
        if not _done(response):
            waiting = [i.url for i in response.items if i.status not in ("completed", "failed")]
            print(f"  gave up waiting on {len(waiting)} pages: {waiting}")
        return response, warnings
    raise TimeoutError(
        f"batch {batch_id} did not finish in {timeout} s; re-run with --resume to keep waiting"
    )


@dataclass
class PageResult:
    url: str
    status: str
    content: "dict | str | None"
    error: "str | None"
    credits: int
    job_id: "str | None"


def page_results(response) -> list[PageResult]:
    """A batch is 'completed' even when items failed, so every item is read on its own."""
    return [
        PageResult(i.url, i.status, i.result, i.error, i.credits_used or 0, i.job_id)
        for i in response.items
    ]


def extract_pages(client, urls: list[str], timeout: float = 900, poll: float = 5,
                  state_dir: Path | None = None):
    """Up to 50 URLs per batch. -> (page results, schema warnings)."""
    results, warnings = [], []
    for n, start in enumerate(range(0, len(urls), BATCH_MAX)):
        state = state_dir / f"extract.batch-{n}.json" if state_dir else None
        response, found = run_batch(
            client, urls[start : start + BATCH_MAX], timeout, poll, state=state,
            prompt=PROMPT, schema=SCHEMA,
        )
        results += page_results(response)
        warnings += found or []
    return results, warnings


def check_content(content) -> tuple[dict | None, str | None]:
    """-> (content, None) for a usable result, or (None, the reason it is set aside)."""
    if not isinstance(content, dict):
        return None, f"content is a {type(content).__name__}, not an object"
    if content.get("page_type") not in PAGE_TYPES:
        return None, f"page_type is {content.get('page_type')!r}"
    if content.get("business_type") not in BUSINESS_TYPES:
        content = {**content, "business_type": "unknown"}
    return content, None


def page_entry(url: str, role: str, r: PageResult | None) -> dict:
    """One page: what was asked, what came back, and why it was set aside, if it was."""
    if r is None or r.status != "completed":
        content, problem = None, (r.error if r else "no result")
    else:
        content, problem = check_content(r.content)
    sent = {"url": url, "role": role, "content": content, "problem": problem}
    got = {"job_id": r.job_id, "status": r.status, "credits": r.credits} if r else {}
    return {"job_id": None, "status": "missing", "credits": 0} | sent | got


def build_pages(plan: dict[str, list], results: list[PageResult]) -> dict[str, list[dict]]:
    by_url = {r.url.rstrip("/"): r for r in results}
    return {
        domain: [page_entry(url, role, by_url.get(url.rstrip("/"))) for url, role in picks]
        for domain, picks in plan.items()
    }

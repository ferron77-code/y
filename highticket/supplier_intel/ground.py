"""Check every extracted value against the page it came from (Spidra guide step 5c).

An extractor can paraphrase, misread or fill a gap. A value is 'found' (on the
page), 'partial' (most of its words are) or 'not_found'. Every not_found and
partial value goes to a person, with the source link, on a worksheet."""

from __future__ import annotations

import csv
import random
import re
import unicodedata
from pathlib import Path

from .extract import run_batch


def page_texts(client, urls: list[str], timeout: float = 900, poll: float = 5,
               state_dir: Path | None = None) -> dict[str, str]:
    """The same pages as markdown (1 credit each), to check every value against its page.

    A page whose text never arrives is not fatal: its values get 'no_text' and go
    on the worksheet for a person to check."""
    texts: dict[str, str] = {}
    for n, start in enumerate(range(0, len(urls), 50)):
        state = state_dir / f"texts.batch-{n}.json" if state_dir else None
        response, _ = run_batch(
            client, urls[start : start + 50], timeout, poll, state=state, partial_ok=True,
            output="markdown", extract_content_only=True,
        )
        texts |= {i.url: i.result for i in response.items if isinstance(i.result, str)}
    return texts


def norm(text) -> str:
    """Case, spacing and no-break spaces should not decide whether a value is on the page."""
    text = unicodedata.normalize("NFKC", str(text)).casefold().replace("’", "'")
    return " ".join(text.split())


def check_value(value, page_text) -> str:
    if value is None:
        return "empty"
    if not page_text:
        return "no_text"
    wanted, text = norm(value), norm(page_text)
    if wanted in text:
        return "found"
    words = [w for w in re.findall(r"\w+", wanted) if len(w) >= 4]
    return "partial" if words and sum(w in text for w in words) / len(words) >= 0.8 else "not_found"


def ground_record(record: dict, texts: dict[str, str]) -> dict:
    """Adds a grounding verdict to every field that has a value. texts: page url -> text."""
    index = {url.rstrip("/"): text for url, text in texts.items()}
    for fact in record["fields"].values():
        if fact:
            fact["grounding"] = check_value(fact["value"], index.get(fact["source_url"].rstrip("/")))
    return record


VERDICT_ORDER = {"not_found": 0, "partial": 1, "no_text": 2, "found": 3}
WORKSHEET_COLUMNS = (
    "domain", "field", "value", "source_url", "job_id", "grounding", "sampled",
    "verified", "notes",
)


def worksheet_rows(records: list[dict], sample_rate: float = 0.2, seed: int = 0) -> list[dict]:
    """One row per value a person should check: every doubtful value, plus a random
    sample of the 'found' ones, doubtful first. 'verified' and 'notes' are left blank."""
    rng = random.Random(seed)
    rows = []
    for r in records:
        for name, f in r["fields"].items():
            if not f:
                continue
            doubtful = f.get("grounding") != "found"
            sampled = not doubtful and rng.random() < sample_rate
            if doubtful or sampled:
                rows.append({
                    "domain": r["domain"], "field": name, "value": f["value"],
                    "source_url": f["source_url"], "job_id": f["job_id"],
                    "grounding": f.get("grounding"), "sampled": "yes" if sampled else "",
                    "verified": "", "notes": "",
                })
    return sorted(rows, key=lambda x: (VERDICT_ORDER.get(x["grounding"], 9), x["domain"], x["field"]))


def write_worksheet(rows: list[dict], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=WORKSHEET_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path

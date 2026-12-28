"""Offline tests: every step of the pipeline, plus a full run and a refresh against a
fake Spidra client. No network, no key, no credits. Domains are reserved .test names."""

from __future__ import annotations

import csv
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from supplier_intel import store
from supplier_intel.config import Query, QuerySet, load_settings
from supplier_intel.discover import collect, flags_for, registrable_domain, search_credits
from supplier_intel.ground import check_value, ground_record
from supplier_intel.merge import country_from_region, merge_supplier, resolve_country
from supplier_intel.pages import drop_translations, pick_pages
from supplier_intel.pipeline import estimate, run_query_set
from supplier_intel.select_suppliers import propose_selection

ROOT = Path(__file__).resolve().parent.parent


# ---- unit checks -------------------------------------------------------------


def test_shared_platforms_stay_apart():
    a = registrable_domain("https://example-store-one.myshopify.com/")
    b = registrable_domain("https://example-store-two.myshopify.com/")
    assert a != b
    assert registrable_domain("https://www.shop.northsauna.test/x") == "northsauna.test"


@pytest.mark.parametrize("title,url,expected", [
    ("10 best infrared saunas of 2026", "https://a.test/", ["listicle"]),
    ("Cold Plunge Buyer's Guide", "https://a.test/blog/guide", ["article_path", "listicle"]),
    ("Sauna safety | Health Dept", "https://health.state.gov/sauna", ["institution"]),
    ("Northfold Saunas | Infrared saunas made in Oregon", "https://a.test/", []),
])
def test_flags(title, url, expected):
    assert sorted(flags_for(title, url)) == expected


def hit(q, url, title, pos, country="us"):
    return {"query_id": q, "country": country, "url": url, "title": title, "position": pos}


def test_domain_flagged_only_if_every_result_is():
    rows = [
        hit("q1", "https://northsauna.test/", "North Sauna | Infrared saunas", 1),
        hit("q2", "https://northsauna.test/blog/best-saunas", "10 best saunas", 2),
        hit("q1", "https://saunamag.test/top-10", "Top 10 saunas", 2),
    ]
    by = {c.domain: c for c in collect(rows)}
    assert by["northsauna.test"].flags == []
    assert by["northsauna.test"].queries == ["q1", "q2"]
    assert by["saunamag.test"].flags  # every result flagged
    assert search_credits(rows) == 2  # q1: 2 results -> 1, q2: 1 result -> 1


def test_selection_rule_cap_pins_blocks():
    rows = [hit(f"q{i}", f"https://s{n}.test/", f"S{n} saunas", n, "us")
            for n in range(1, 7) for i in range(1, 8 - n)]
    cands = collect(rows)
    picked = propose_selection(cands, size=3, per_country=2)
    assert [c.domain for c, _ in picked] == ["s1.test", "s2.test"]  # US cap of 2
    picked = propose_selection(cands, size=3, per_country=10, pins=["pinned.test"], blocks=["s1.test"])
    assert [c.domain for c, _ in picked] == ["pinned.test", "s2.test", "s3.test", "s4.test"]
    assert picked[0][1].startswith("pinned")


def test_pick_pages_prefers_dealer_program():
    links = [
        "https://acme.test/products",
        "https://acme.test/find-a-dealer",
        "https://acme.test/pages/become-a-dealer",
        "https://acme.test/contact-us",
        "https://acme.test/es/contact-us",
        "https://acme.test/pages/partner-affiliate-program",
        "https://other.test/contact",
    ]
    assert drop_translations(links) == [u for u in links if "/es/" not in u]
    picks = pick_pages("https://acme.test/", links)
    assert picks == [
        ("https://acme.test/", "home"),
        ("https://acme.test/contact-us", "contact"),
        ("https://acme.test/pages/become-a-dealer", "dealer"),
        ("https://acme.test/pages/partner-affiliate-program", "affiliate"),
    ]
    # an affiliate page is never mistaken for the dealer page
    only = ["https://b.test/partner-affiliate-program"]
    assert pick_pages("https://b.test/", only) == [
        ("https://b.test/", "home"), ("https://b.test/partner-affiliate-program", "affiliate")]
    assert pick_pages("https://acme.test/", []) == [("https://acme.test/", "home")]


def test_merge_keeps_sources_and_records_conflicts():
    pages = [
        {"url": "https://n.test/", "role": "home", "job_id": "j1",
         "content": {"company_name": "North Sauna Co", "offering": "Infrared saunas",
                     "business_type": "manufacturer", "product_categories": ["Infrared saunas"]}},
        {"url": "https://n.test/contact", "role": "contact", "job_id": "j2",
         "content": {"company_name": "North Sauna Company", "city": "Bend", "region": "Oregon",
                     "country": "USA", "product_categories": ["infrared  saunas", "Heaters"]}},
    ]
    rec = merge_supplier("n.test", pages)
    assert rec["fields"]["company_name"]["source_url"] == "https://n.test/"
    assert rec["fields"]["city"]["source_url"] == "https://n.test/contact"
    assert rec["fields"]["address_text"] is None  # null, never a guess
    assert [c["field"] for c in rec["conflicts"]] == ["company_name"]
    assert rec["categories"] == ["Infrared saunas", "Heaters"]
    ground_record(rec, {"https://n.test/": "North Sauna Co. Infrared saunas.",
                        "https://n.test/contact": "Bend, Oregon, United States"})
    assert rec["fields"]["company_name"]["grounding"] == "found"
    assert rec["fields"]["country"]["grounding"] == "not_found"  # page says United States


@pytest.mark.parametrize("text,code", [
    ("USA", "US"), ("United States", "US"), ("U.S.A.", "US"), ("Canada", "CA"),
    ("England", "GB"), ("Narnia", None), ("North America", None), (None, None),
])
def test_resolve_country(text, code):
    assert resolve_country(text) == code


@pytest.mark.parametrize("region,code", [("Tennessee", "US"), ("TN", "US"), ("idaho", "US"),
                                         ("Ontario", "CA"), ("Guangdong", None), ("", None), (None, None)])
def test_country_from_region(region, code):
    # the scrape once put a ZIP (37167) or a state (Idaho) in the country field
    assert resolve_country("37167") is None and country_from_region(region) == code


def test_check_value():
    assert check_value(None, "x") == "empty"
    assert check_value("Bend", "") == "no_text"
    assert check_value("Bend,  OR", "Visit us in bend, or today") == "found"
    assert check_value("Infrared sauna manufacturer Oregon", "infrared sauna manufacturer in oregon") == "partial"
    assert check_value("Florida", "Oregon") == "not_found"


def test_settings_and_query_sets_load():
    settings = load_settings()
    assert settings.thresholds["price_floor_usd"] == 1000
    assert settings.thresholds["search_demand_min_monthly"] == 30000
    assert settings.thresholds["margin_min_pct"] == 20
    assert settings.thresholds["map_enforcement_required"] is True
    sets = settings.query_sets
    assert sets["saunas"].enabled and sets["cold_plunges"].enabled
    assert all(len(qs.queries) == 8 for qs in sets.values())
    assert not sets["golf_simulators"].enabled  # templates stay off until confirmed
    est = estimate(settings, sets["saunas"])
    assert est["total_max"] == 16 + 12 + 96 + 48  # 12 suppliers x 4 pages


# ---- full run against a fake Spidra --------------------------------------------


SITES = {
    "northsauna.test": {
        "/": ("North Sauna Co | Infrared saunas made in Oregon",
              {"company_name": "North Sauna Co", "offering": "Infrared saunas made in Oregon",
               "business_type": "manufacturer", "product_categories": ["Infrared saunas"]}),
        "/contact": ("Contact North Sauna Co, 12 Pine St, Bend, Oregon, USA",
                     {"company_name": "North Sauna Co", "address_text": "12 Pine St, Bend, Oregon",
                      "city": "Bend", "region": "Oregon", "country": "USA"}),
        "/become-a-dealer": ("Become a dealer: apply to sell North Sauna Co saunas in your region.",
                             {"dealer_program_text": "apply to sell North Sauna Co saunas in your region"}),
        "/affiliate-program": ("Join our affiliate program and earn 10% on every sauna sold.",
                               {"affiliate_program_text": "earn 10% on every sauna sold"}),
    },
    "fjordheat.test": {
        "/": ("Fjord Heat | Barrel saunas", {"company_name": "Fjord Heat", "offering": "Outdoor barrel saunas",
                                             "business_type": "manufacturer", "country": "Canada"}),
        "/about": ("Fjord Heat is based in Canada.", {"company_name": "Fjord Heat Ltd", "country": "Canada"}),
    },
    "saunadepot.test": {
        "/": ("Sauna Depot - we sell every brand", {"company_name": "Sauna Depot",
              "offering": "Retailer of sauna brands", "business_type": "retailer"}),
    },
    "deadsite.test": {},  # pages fail
}


class FakeSpidra:
    def __init__(self, sites, search_index):
        self.sites, self.search_index = sites, search_index
        self.batches, self.calls = {}, {"search": 0, "map": 0, "batch": 0}

    def search(self, text, **kw):
        assert len(kw.get("exclude_domains") or []) <= 20, "Spidra refuses more than 20"
        self.calls["search"] += 1
        hits = [NS(url=u, title=t, position=i + 1) for i, (u, t) in enumerate(self.search_index.get(text, []))]
        return NS(data=NS(web=hits))

    def map(self, url, **kw):
        self.calls["map"] += 1
        domain = registrable_domain(url)
        links = [NS(url=f"https://{domain}{p}") for p in self.sites.get(domain, {}) if p != "/"]
        return NS(links=links, credits_used=1 if links else 0)

    def start_batch_scrape(self, urls, **opts):
        self.calls["batch"] += 1
        items = []
        for n, url in enumerate(urls):
            domain = registrable_domain(url)
            path = "/" + url.split("/", 3)[3] if url.count("/") >= 3 else "/"
            page = self.sites.get(domain, {}).get(path.rstrip("/") or "/")
            if not page:
                items.append(NS(url=url, status="failed", result=None, error="HTTP 503",
                                credits_used=0, job_id=None))
                continue
            text, data = page
            result = text if opts.get("output") == "markdown" else {"page_type": "supplier_own_site", **data}
            items.append(NS(url=url, status="completed", result=result, error=None,
                            credits_used=1 if opts.get("output") == "markdown" else 2,
                            job_id=f"job-{self.calls['batch']}-{n}"))
        batch_id = f"b{self.calls['batch']}"
        self.batches[batch_id] = NS(items=items, total_urls=len(items),
                                    completed_count=sum(i.status == "completed" for i in items),
                                    failed_count=sum(i.status == "failed" for i in items))
        return NS(batch_id=batch_id, schema_warnings=None)

    def get_batch_scrape(self, batch_id):
        return self.batches[batch_id]

    def retry_batch_scrape(self, batch_id):
        self.calls["retry"] = self.calls.get("retry", 0) + 1
        return 0  # nothing changes: the dead site stays dead


@pytest.fixture
def env(tmp_path):
    settings = load_settings()
    settings.db_path = tmp_path / "s.sqlite"
    settings.runs_dir = tmp_path / "runs"
    qs = QuerySet(
        name="saunas", category="Saunas", price_band_low=3000, price_band_high=9000,
        queries=[Query("q1", "infrared sauna manufacturer", "us"),
                 Query("q2", "barrel sauna manufacturer", "us")],
        seed_brands=["North Sauna", "Clearlight"],
    )
    index = {
        "infrared sauna manufacturer": [
            ("https://www.northsauna.test/", "North Sauna Co | Infrared saunas"),
            ("https://saunablog.test/best-saunas", "10 best infrared saunas"),
            ("https://saunadepot.test/", "Sauna Depot"),
            ("https://deadsite.test/", "Dead Site Saunas"),
            ("https://www.trustpilot.com/review/northsauna.test", "North Sauna reviews"),
        ],
        "barrel sauna manufacturer": [
            ("https://fjordheat.test/", "Fjord Heat | Barrel saunas"),
            ("https://northsauna.test/barrel", "Barrel saunas | North Sauna Co"),
        ],
    }
    return settings, qs, FakeSpidra(SITES, index), store.open_db(settings.db_path)


def test_full_run_then_search(env):
    settings, qs, client, db = env
    assert len(settings.exclude_for(qs)) > 20  # more than Spidra takes in one search
    summary = run_query_set(client, settings, qs, db, poll=0)

    assert summary["results"] == 6  # the trustpilot result (exclusion #29) was dropped here
    assert summary["selected"] == 4  # the listicle is never selected
    assert summary["saved"] == 3  # the dead site's pages all failed
    saved = store.rows_for_set(db, "saunas")
    assert set(saved) == {"northsauna.test", "fjordheat.test", "saunadepot.test"}
    # a retailer is kept (it shows who already sells the category) but labelled as one
    assert saved["saunadepot.test"]["business_type"] == "retailer"
    assert saved["northsauna.test"]["business_type"] == "manufacturer"
    north = store.supplier_detail(db, "northsauna.test")
    assert north["supplier"]["country_code"] == "US"
    assert north["supplier"]["dealer_program_text"].startswith("apply to sell")
    assert north["supplier"]["affiliate_program_text"] == "earn 10% on every sauna sold"
    assert north["supplier"]["partner_model"] == "both"
    assert saved["fjordheat.test"]["partner_model"] == "unknown"
    facts = {f["field"]: f for f in north["facts"]}
    assert facts["city"]["source_url"] == "https://northsauna.test/contact"
    assert all(f["grounding"] == "found" for f in facts.values())
    assert summary["seed_brands_found"]["North Sauna"] == ["northsauna.test"]
    assert summary["seed_brands_found"]["Clearlight"] == []

    # price floor: a $3k-$9k category clears $1,000 but not $10,000
    assert {r["domain"] for r in store.search(db, "sauna", min_price=1000)} >= {"northsauna.test"}
    assert store.search(db, "sauna", min_price=10000) == []
    assert [r["domain"] for r in store.search(db, "barrel", country="CA")] == ["fjordheat.test"]
    assert store.search(db, "", query_set="saunas", min_price=1000)

    # worksheet: every doubtful value is on it, with a blank verdict column
    with open(summary["worksheet"], encoding="utf-8") as fh:
        sheet = list(csv.DictReader(fh))
    assert all(r["verified"] == "" for r in sheet)
    n = store.import_reviews(db, [{**sheet[0], "verified": "yes", "notes": "checked"}], "now") if sheet else 0
    assert n == (1 if sheet else 0)


def test_resume_reuses_stages(env):
    settings, qs, client, db = env
    first = run_query_set(client, settings, qs, db, poll=0, run_id="r1")
    calls = dict(client.calls)
    again = run_query_set(client, settings, qs, db, poll=0, run_id="r1")
    assert client.calls == calls  # nothing re-bought
    assert again["saved"] == first["saved"]


def test_refresh_rechecks_known_and_reports_changes(env):
    settings, qs, client, db = env
    run_query_set(client, settings, qs, db, poll=0, run_id="r1")
    first_seen = store.supplier_detail(db, "northsauna.test")["supplier"]["first_seen"]

    # the supplier moves, another vanishes from search and goes offline
    sites = {**SITES, "northsauna.test": {**SITES["northsauna.test"]}}
    sites["northsauna.test"]["/contact"] = (
        "Contact North Sauna Co, 9 Elm Rd, Boise, Idaho, USA",
        {"company_name": "North Sauna Co", "address_text": "9 Elm Rd, Boise, Idaho",
         "city": "Boise", "region": "Idaho", "country": "USA"})
    sites["fjordheat.test"] = {}
    client.sites = sites
    client.search_index["barrel sauna manufacturer"] = []

    summary = run_query_set(client, settings, qs, db, refresh=True, poll=0, run_id="r2")
    d = summary["diff"]
    assert {"domain": "northsauna.test", "field": "city", "old": "Bend", "new": "Boise"} in d["changed"]
    assert d["unreachable"] == ["fjordheat.test"]
    assert "fjordheat.test" in d["no_longer_in_search"]
    north = store.supplier_detail(db, "northsauna.test")["supplier"]
    assert north["first_seen"] == first_seen  # survives a refresh
    assert store.supplier_detail(db, "fjordheat.test")["supplier"]["status"] == "unreachable"


def test_batch_resume_retry_and_partial(tmp_path):
    from supplier_intel.extract import run_batch

    client = FakeSpidra(SITES, {})
    state = tmp_path / "b.json"
    urls = ["https://northsauna.test/", "https://deadsite.test/"]
    resp, _ = run_batch(client, urls, timeout=5, poll=0, state=state)
    assert resp.failed_count == 1 and client.calls["retry"] == 1  # failed page retried once
    assert client.calls["batch"] == 1
    run_batch(client, urls, timeout=5, poll=0, state=state)  # resumed: same batch, no new one
    assert client.calls["batch"] == 1

    # a batch that never finishes: raise for extraction, partial for page text
    client.batches["b1"].completed_count = 0
    client.batches["b1"].failed_count = 0
    with pytest.raises(TimeoutError):
        run_batch(client, urls, timeout=0, poll=0, state=state)
    resp, _ = run_batch(client, urls, timeout=0, poll=0, state=state, partial_ok=True)
    assert resp.total_urls == 2


def test_budget_check(tmp_path):
    from supplier_intel.pipeline import Stages, _check_budget

    poor = NS(account=lambda: NS(credits=NS(remaining=10)))
    stages = Stages(tmp_path / "run")
    with pytest.raises(SystemExit):
        _check_budget(poor, stages, pages=30)
    (stages.dir / "extract.batch-0.json").write_text("{}")  # already queued and paid
    _check_budget(poor, stages, pages=30)


def test_seed_brands_match_the_brand_not_the_product_word():
    from supplier_intel.discover import Candidate, seed_brand_report

    cands = [
        Candidate("plunge.com", "https://plunge.com/", "Plunge | Cold plunges"),
        Candidate("plungezero.com", "https://plungezero.com/", "Plunge Zero tubs"),
        Candidate("coldtub.test", "https://coldtub.test/", "Best cold plunge tubs"),
        Candidate("infraredsauna.com", "https://infraredsauna.com/", "Clearlight® Saunas: Home"),
    ]
    got = seed_brand_report(cands, ["Plunge", "Clearlight", "Arctic Plunge"])
    assert got == {"Plunge": ["plunge.com", "plungezero.com"],
                   "Clearlight": ["infraredsauna.com"], "Arctic Plunge": []}


def test_blocked_suppliers_hidden_and_never_reselected(env):
    settings, qs, client, db = env
    run_query_set(client, settings, qs, db, poll=0, run_id="r1")
    assert any(r["domain"] == "saunadepot.test" for r in store.search(db, "sauna"))
    qs.block_domains = ["saunadepot.test"]
    assert store.apply_blocks(db, [qs]) == ["saunadepot.test"]
    assert all(r["domain"] != "saunadepot.test" for r in store.search(db, "sauna"))
    assert store.supplier_detail(db, "saunadepot.test")["supplier"]["status"] == "blocked"
    summary = run_query_set(client, settings, qs, db, refresh=True, poll=0, run_id="r2")
    assert all(c["domain"] != "saunadepot.test" for c in summary["diff"]["changed"])
    assert store.supplier_detail(db, "saunadepot.test")["supplier"]["status"] == "blocked"

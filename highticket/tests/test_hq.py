"""Offline tests for High Ticket HQ. No network, no keys."""

from __future__ import annotations

import csv
import json
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from hq import store, views
from hq.imports import RESEARCH_COLUMNS, import_contacts, import_research, import_terms
from hq.web import App, serve
from product_finder.ideas import import_ideas
from supplier_intel import store as supplier_store

NOW = "2026-12-19T10:00:00+00:00"
TH = {"price_floor_usd": 1000, "search_demand_min_monthly": 30000, "margin_min_pct": 20,
      "map_enforcement_required": True, "seasonality_peak_to_trough": 2.0,
      "trend_must_not_fall": True, "trend_fall_tolerance_pct": 10, "demand_measure": "primary"}
SETS = {
    "saunas": SimpleNamespace(name="saunas", category="saunas", price_band_low=3000,
                              price_band_high=9000, price_band_source="test"),
    "cold_plunges": SimpleNamespace(name="cold_plunges", category="cold plunges", price_band_low=2500,
                                    price_band_high=15000, price_band_source="test"),
}


def write_csv(path, columns, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)
    return path


@pytest.fixture
def db(tmp_path):
    d = store.open_db(tmp_path / "t.sqlite")
    scraped = dict.fromkeys(supplier_store.COLUMNS) | {
        "domain": "finnleo.com", "name": "Finnleo", "business_type": "manufacturer",
        "partner_model": "dealer", "dealer_program_text": "Become a dealer", "country_code": "US"}
    supplier_store.save_supplier(d, scraped, {"fields": {}, "conflicts": []}, [], NOW)
    supplier_store.put(d, "supplier_sets", {"domain": "finnleo.com", "query_set": "saunas",
                                            "category": "saunas", "price_band_low": 3000,
                                            "price_band_high": 9000})
    d.commit()
    return d


def research_file(tmp_path):
    return write_csv(tmp_path / "research.csv", RESEARCH_COLUMNS, [
        {"domain": "https://www.infraredsauna.com/resellers", "name": "Clearlight",
         "business_type": "manufacturer", "partner_model": "affiliate", "query_sets": "saunas",
         "offering": "infrared saunas", "source_url": "https://infraredsauna.com/resellers"},
        {"domain": "havenofheat.com", "name": "Haven Of Heat", "business_type": "distributor",
         "query_sets": "saunas;cold_plunges", "notes": "ask about wholesale"},
        {"domain": "finnleo.com", "dealer_program_text": "Sells only through dealers",
         "program_url": "https://www.finnleo.com/become-a-dealer",
         "source_url": "https://www.finnleo.com/become-a-dealer"},
    ])


def test_research_adds_new_and_notes_existing_without_overwriting(db, tmp_path):
    out = import_research(db, research_file(tmp_path), SETS, NOW)
    assert out == {"added": ["infraredsauna.com", "havenofheat.com"], "noted": ["finnleo.com"]}
    finnleo = db.execute("SELECT * FROM suppliers WHERE domain = 'finnleo.com'").fetchone()
    assert finnleo["dealer_program_text"] == "Become a dealer" and finnleo["origin"] is None
    assert db.execute("SELECT origin FROM suppliers WHERE domain = 'infraredsauna.com'").fetchone()[0] == "research"
    notes = {r["field"]: r["value"] for r in db.execute(
        "SELECT * FROM research_notes WHERE domain = 'finnleo.com'")}
    assert notes["dealer_program_text"] == "Sells only through dealers"
    # research rows are searchable, but a refresh never re-scrapes them
    assert {r["domain"] for r in supplier_store.search(db, "infrared")} == {"infraredsauna.com"}
    assert set(supplier_store.rows_for_set(db, "saunas", scraped_only=True)) == {"finnleo.com"}
    assert len(supplier_store.rows_for_set(db, "saunas")) == 3


def test_research_rejects_unknown_set(db, tmp_path):
    bad = write_csv(tmp_path / "bad.csv", RESEARCH_COLUMNS,
                    [{"domain": "x.com", "query_sets": "golf"}])
    with pytest.raises(ValueError, match="unknown query set"):
        import_research(db, bad, SETS, NOW)


def test_supplier_and_distributor_views(db, tmp_path):
    import_research(db, research_file(tmp_path), SETS, NOW)
    makers = [r["domain"] for r in views.suppliers(db, "supplier")]
    dists = [r["domain"] for r in views.suppliers(db, "distributor")]
    assert makers == ["finnleo.com", "infraredsauna.com"]  # dealer programs first
    assert dists == ["havenofheat.com"]
    assert [r["domain"] for r in views.suppliers(db, "supplier", model="affiliate")] == ["infraredsauna.com"]
    assert [r["domain"] for r in views.suppliers(db, "distributor", query_set="cold_plunges")] == ["havenofheat.com"]


def test_contact_rules():
    store.check_contact("role_email", "Dealers@finnleo.com", "")
    store.check_contact("form", "https://finnleo.com/contact", "")
    with pytest.raises(store.ContactError, match="shared inbox"):
        store.check_contact("role_email", "jane.doe@finnleo.com", "")
    with pytest.raises(store.ContactError, match="source"):
        store.check_contact("person", "Jane Doe, jane@finnleo.com", "")
    store.check_contact("person", "Jane Doe, jane@finnleo.com", "her card, trade show 2027")
    with pytest.raises(store.ContactError):
        store.check_contact("fax", "123", "")


def test_contacts_and_terms_imports(db, tmp_path):
    f = write_csv(tmp_path / "c.csv", ("domain", "kind", "label", "value", "source", "added_by"), [
        {"domain": "finnleo.com", "kind": "role_email", "label": "Dealers", "value": "dealers@finnleo.com"},
        {"domain": "finnleo.com", "kind": "role_email", "value": "john.smith@finnleo.com"},
        {"domain": "finnleo.com", "kind": "phone", "value": "+1 800 555 0100", "source": "contact page"},
    ])
    n, problems = import_contacts(db, f, NOW)
    assert n == 2 and len(problems) == 1 and "line 3" in problems[0]
    t = write_csv(tmp_path / "t.csv", ("domain", "dealer_margin_pct", "map_policy", "dealer_pricing", "source"), [
        {"domain": "finnleo.com", "dealer_margin_pct": "32%", "map_policy": "Enforced",
         "dealer_pricing": "32% off MSRP", "source": "price list"}])
    assert import_terms(db, t, NOW) == 1
    row = db.execute("SELECT * FROM supplier_terms").fetchone()
    assert row["dealer_margin_pct"] == 32 and row["map_policy"] == "enforced"
    bad = write_csv(tmp_path / "b.csv", ("domain", "map_policy"), [{"domain": "finnleo.com", "map_policy": "maybe"}])
    with pytest.raises(ValueError):
        import_terms(db, bad, NOW)
    s = views.suppliers(db, "supplier")[0]
    assert s["margin_pct"] == 32 and s["contacts"] == 2


def test_public_source_terms_stay_unverified(db):
    store.put_terms(db, "finnleo.com", {"application_url": "https://www.finnleo.com/become-a-dealer",
                                        "source": "public page"}, NOW)
    row = db.execute("SELECT * FROM supplier_terms").fetchone()
    assert row["verified_by"] is None and row["verified_at"] is None and row["map_policy"] == "unknown"
    o = views.overview(db)
    assert o["terms_verified"] == 0 and o["terms_recorded"] == 1
    store.put_terms(db, "finnleo.com", {"dealer_margin_pct": "30", "verified_by": "Ferron"}, NOW)
    assert views.overview(db)["terms_verified"] == 1


def test_board_moves_keep_order_and_log(db, tmp_path):
    import_research(db, research_file(tmp_path), SETS, NOW)
    for d in ("finnleo.com", "infraredsauna.com", "havenofheat.com"):
        store.add_card(db, d, NOW)
    order = lambda st: [c["domain"] for c in next(s for s in views.board(db)["stages"] if s["key"] == st)["cards"]]  # noqa: E731
    assert order("to_contact") == ["finnleo.com", "infraredsauna.com", "havenofheat.com"]
    store.move_card(db, "havenofheat.com", "to_contact", "finnleo.com", NOW)
    assert order("to_contact") == ["havenofheat.com", "finnleo.com", "infraredsauna.com"]
    store.move_card(db, "finnleo.com", "contacted", None, NOW)
    assert order("to_contact") == ["havenofheat.com", "infraredsauna.com"]
    assert order("contacted") == ["finnleo.com"]
    store.update_card(db, "finnleo.com", {"next_step": "follow up", "next_date": "2027-01-05",
                                          "log": "emailed dealers@"}, NOW)
    log = views.supplier(db, "finnleo.com")["log"]
    assert [x["note"] or f"{x['from_stage']}->{x['to_stage']}" for x in log] == [
        "emailed dealers@", "to_contact->contacted", "added to board"]
    store.remove_card(db, "finnleo.com", NOW)
    assert order("contacted") == []
    with pytest.raises(KeyError):
        store.add_card(db, "nobody.com", NOW)
    with pytest.raises(ValueError):
        store.move_card(db, "havenofheat.com", "won", None, NOW)


def test_product_explorer(db, tmp_path):
    ideas = tmp_path / "ideas.csv"
    ideas.write_text(
        "name,category,bucket,typical_price_usd,price_low_usd,price_high_usd,price_source,keywords,"
        "query_set,top_brands,example_stores,reason_hot,complementary,store_name_ideas,notes\n"
        "Barrel sauna,saunas,tailored,6500,4800,9900,https://x.test/p,barrel sauna;outdoor sauna,"
        "saunas,Almost Heaven;Dundalk,,,sauna heater;cold plunge,,\n"
        "Cold plunge,cold plunges,hot_now,7990,,,,cold plunge,cold_plunges,,,,,,\n", encoding="utf-8")
    import_ideas(db, ideas, NOW)
    months = [f"2026-{m:02d}" for m in range(1, 13)]
    series = [50000, 60000, 40000, 30000, 25000, 20000, 20000, 25000, 30000, 45000, 60000, 70000]
    supplier_store.put(db, "keyword_demand", {"keyword": "barrel sauna", "monthly_volume": 40000,
                                              "series": json.dumps(series), "months": json.dumps(months)})
    db.commit()
    data = views.products(db, TH, NOW)
    assert data["niches"] == ["cold plunges", "saunas"]
    p = next(x for x in data["products"] if x["name"] == "Barrel sauna")
    assert p["demand"] == 40000 and p["peaks"] == ["Feb", "Nov", "Dec"] and len(p["series"]) == 12
    assert p["complementary"] == ["sauna heater", "cold plunge"] and p["brands"] == ["Almost Heaven", "Dundalk"]
    assert p["suppliers"] == 1 and p["dealer_suppliers"] == 1
    assert [x["name"] for x in views.products(db, TH, NOW, "cold plunges")["products"]] == ["Cold plunge"]


def test_web_app_needs_key_and_round_trips(db, tmp_path):
    import_research(db, research_file(tmp_path), SETS, NOW)
    path = db.execute("PRAGMA database_list").fetchone()[2]
    db.close()
    app = App(path, TH, key="k3y")
    server = serve(app, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(p, body=None, key="k3y"):
        req = urllib.request.Request(base + p + (("&" if "?" in p else "?") + "key=" + key if key else ""),
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            call("/api/overview", key="")
        assert e.value.code == 401
        with pytest.raises(urllib.error.HTTPError) as e:
            call("/api/board/add", {"domain": "finnleo.com"}, key="wrong")
        assert e.value.code == 401
        assert call("/api/overview")["suppliers"] == 3
        assert [s["domain"] for s in call("/api/suppliers?kind=distributor")] == ["havenofheat.com"]
        call("/api/board/add", {"domain": "finnleo.com"})
        call("/api/board/move", {"domain": "finnleo.com", "stage": "replied"})
        board = call("/api/board")
        assert [c["domain"] for c in board["stages"][2]["cards"]] == ["finnleo.com"]
        with pytest.raises(urllib.error.HTTPError) as e:
            call("/api/contacts", {"domain": "finnleo.com", "kind": "role_email", "value": "bob@finnleo.com"})
        assert e.value.code == 400
        call("/api/terms", {"domain": "finnleo.com", "dealer_margin_pct": "30", "map_policy": "enforced"})
        detail = call("/api/supplier?domain=finnleo.com")
        assert detail["terms"]["dealer_margin_pct"] == 30 and detail["card"]["stage"] == "replied"
        assert detail["research"][0]["field"] == "dealer_program_text"
        # the key link sets a cookie and redirects to a clean address that then works
        import http.cookiejar
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        with opener.open(base + "/?key=k3y") as r:
            assert r.geturl() == base + "/" and "High Ticket HQ" in r.read().decode()
    finally:
        server.shutdown()


def test_export_page_bundles_data_and_drops_server_calls(db, tmp_path):
    from hq.page import export
    store.add_card(db, "finnleo.com", NOW)
    page, data = export(db, {}, NOW, tmp_path / "out")
    html = page.read_text()
    assert "<!doctype" not in html.lower() and html.startswith("<title>High Ticket HQ</title>")
    assert 'name="claude:search"' in html and "fetch(path" not in html and 'fetch("hq-data.json")' in html
    b = json.loads(data.read_text())
    assert [c["domain"] for c in b["cards"]] == ["finnleo.com"]
    assert "finnleo.com" in b["details"] and b["suppliers"][0]["_text"]

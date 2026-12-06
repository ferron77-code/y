"""Offline tests for the product finder (Phase 2). No network, no keys."""

from __future__ import annotations

import json

import pytest

from product_finder import store
from product_finder.demand import number_range, parse_export, seasonality, trend_pct
from product_finder.ideas import import_ideas, import_verifications
from product_finder.report import write_csv, write_html
from product_finder.score import score_all
from supplier_intel import store as supplier_store

TH = {
    "price_floor_usd": 1000, "search_demand_min_monthly": 30000, "margin_min_pct": 20,
    "map_enforcement_required": True, "seasonality_peak_to_trough": 2.0,
    "trend_must_not_fall": True, "trend_fall_tolerance_pct": 10, "demand_measure": "primary",
}
MONTHS = [f"Searches: {m} {y}" for y, ms in ((2025, ["Dec"]), (2026, [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov"])) for m in ms]


def keyword_planner_file(path, rows):
    """The shape Google Keyword Planner downloads: UTF-16, tabs, two title lines."""
    header = ["Keyword", "Currency", "Avg. monthly searches", "Three month change", "YoY change",
              "Competition", "Competition (indexed value)", "Top of page bid (low range)",
              "Top of page bid (high range)", *MONTHS]
    lines = ["Keyword Stats 2026-12-06 at 04_40_00", "December 1, 2025 - November 30, 2026",
             "\t".join(header)]
    for kw, avg, series in rows:
        lines.append("\t".join([kw, "USD", avg, "0%", "0%", "High", "80", "1.10", "4.20",
                                *(str(x) for x in series)]))
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-16"))
    return path


def test_number_range():
    assert number_range("12,100") == (12100, 12100)
    assert number_range("10K – 100K") == (10000, 100000)
    assert number_range("1.2K") == (1200, 1200)
    assert number_range("") == (None, None)


def test_keyword_planner_export(tmp_path):
    flat = [40000] * 12
    f = keyword_planner_file(tmp_path / "kp.csv", [
        ("Golf Simulator", "40,500", flat),
        ("home golf simulator", "10K – 100K", flat),
    ])
    recs = {r["keyword"]: r for r in parse_export(f)}
    assert recs["Golf Simulator"]["monthly_volume"] == 40500
    assert recs["Golf Simulator"]["months"][0] == "2025-12"
    assert recs["Golf Simulator"]["months"][-1] == "2026-11"
    assert recs["Golf Simulator"]["cpc_high"] == 4.2
    assert recs["home golf simulator"]["monthly_volume"] is None
    assert (recs["home golf simulator"]["volume_low"], recs["home golf simulator"]["volume_high"]) == (10000, 100000)


def test_semrush_export(tmp_path):
    f = tmp_path / "semrush.csv"
    f.write_text('Keyword,Intent,Volume,Trend,Keyword Difficulty,CPC (USD)\n'
                 'cold plunge,Commercial,49500,"0.5,0.5,0.5,0.5,0.5,0.5,1,1,1,1,1,1",60,2.5\n',
                 encoding="utf-8")
    (rec,) = parse_export(f)
    assert rec["monthly_volume"] == 49500
    assert len(rec["series"]) == 12 and rec["series"][-1] > rec["series"][0]
    assert trend_pct(rec["series"]) == 100.0


def test_trend_and_seasonality():
    assert trend_pct([100] * 12) == 0.0
    assert trend_pct([100] * 6 + [80] * 6) == -20.0
    assert trend_pct([1, 2]) is None
    months = [f"2026-{m:02d}" for m in range(1, 13)]
    seasonal, peaks = seasonality([100, 90, 50, 40, 40, 40, 40, 40, 50, 90, 100, 110], months, 2.0)
    assert seasonal and peaks == ["Jan", "Nov", "Dec"]  # within 85% of the peak
    assert seasonality([100] * 12, months, 2.0) == (False, ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                                           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])


@pytest.fixture
def db(tmp_path):
    d = store.open_db(tmp_path / "x.sqlite")
    # one Phase 1 supplier with a dealer program, in a golf query set
    row = {"domain": "swingbay.test", "name": "SwingBay Simulators", "offering": "Home golf simulator bays",
           "business_type": "manufacturer", "partner_model": "dealer", "categories": "golf simulators"}
    supplier_store.save_supplier(d, row, {"fields": {}}, [], "2026-12-06")
    supplier_store.put(d, "supplier_sets", {"domain": "swingbay.test", "query_set": "golf_simulators",
                                            "category": "Golf", "price_band_low": 15000,
                                            "price_band_high": 60000})
    d.commit()
    return d


def test_import_scores_and_report(db, tmp_path):
    # a chat answer saved as-is: summary text, then a fenced CSV block
    answer = tmp_path / "answer.md"
    answer.write_text(
        "Here are the 3 strongest picks.\n\n```csv\n"
        "name,category,bucket,typical_price_usd,price_low_usd,price_high_usd,price_source,keywords,"
        "query_set,top_brands,example_stores,reason_hot,complementary,store_name_ideas,notes\n"
        'Home golf simulator,Golf,hot_now,18000,12000,45000,https://shop.test/sim,'
        'golf simulator;home golf simulator,golf_simulators,SwingBay,"a.test; b.test",'
        '"Indoor golf, rising",Hitting mats,golfsimstore.com,Dealer program found\n'
        "Massage chair,Massage,long_term,4500,,,https://shop.test/chair,massage chair,,,,,,,\n"
        "Robot vacuum,Home,hot_now,600,,,https://shop.test/vac,robot vacuum,,,,,,,\n"
        "Sauna blanket,Wellness,hot_now,1500,,,https://shop.test/blanket,sauna blanket,,,,,,,\n"
        "```\nWant more?\n", encoding="utf-8")
    ids = import_ideas(db, answer, "2026-12-06")
    assert ids == ["home-golf-simulator", "massage-chair", "robot-vacuum", "sauna-blanket"]

    rising = [30000, 31000, 32000, 33000, 34000, 35000, 41000, 42000, 43000, 44000, 45000, 46000]
    falling = [60000] * 6 + [40000] * 6
    kp = keyword_planner_file(tmp_path / "kp.csv", [
        ("golf simulator", "40,500", rising), ("massage chair", "49,500", falling),
        ("robot vacuum", "201,000", [201000] * 12), ("sauna blanket", "1K – 10K", [5000] * 12),
    ])
    for rec in parse_export(kp):
        store.put_demand(db, rec, "2026-12-06", "keyword_planner", "kp.csv")
    verify = tmp_path / "verify.csv"
    verify.write_text("product,brand,dealer_cost_usd,retail_price_usd,margin_pct,map_enforced,notes\n"
                      "Home golf simulator,SwingBay,13500,18000,,yes,dealer price list Dec 2026\n",
                      encoding="utf-8")
    assert import_verifications(db, verify, "2026-12-06") == (1, [])

    results = {r["product_id"]: r for r in score_all(db, TH, "2026-12-06")}
    golf = results["home-golf-simulator"]
    assert golf["status"] == "go", golf
    assert golf["margin_pct"] == 25.0 and golf["dealer_suppliers"] == 1
    chair = results["massage-chair"]
    assert chair["status"] == "no" and any("falling" in f for f in chair["fails"])
    assert any("margin not verified" in c for c in chair["checks"])
    assert any("MAP" in c for c in chair["checks"])
    vac = results["robot-vacuum"]
    assert vac["status"] == "no" and any("under the $1,000 floor" in f for f in vac["fails"])
    blanket = results["sauna-blanket"]
    assert blanket["status"] == "no" and any("under 30,000" in f for f in blanket["fails"])

    ordered = score_all(db, TH, "2026-12-06")
    assert ordered[0]["product_id"] == "home-golf-simulator"
    html = write_html(ordered, tmp_path / "s.html", TH, "2026-12-06").read_text(encoding="utf-8")
    assert "Home golf simulator" in html and "prefers-color-scheme: dark" in html
    assert write_csv(ordered, tmp_path / "s.csv").read_text(encoding="utf-8").startswith("status,product")
    saved = db.execute("SELECT status, fails FROM product_scores WHERE product_id = 'massage-chair'").fetchone()
    assert saved[0] == "no" and json.loads(saved[1])


def test_missing_numbers_are_checks_not_guesses(db, tmp_path):
    f = tmp_path / "ideas.csv"
    f.write_text("name,typical_price_usd,keywords\nFire table,,fire table\n", encoding="utf-8")
    import_ideas(db, f, "now")
    (r,) = score_all(db, TH, "now")
    assert r["status"] == "check"
    joined = " | ".join(r["checks"])
    for need in ("retail price unknown", "no search data", "margin not verified",
                 "MAP enforcement not confirmed", "no suppliers"):
        assert need in joined
    assert r["price_usd"] is None and r["demand"] is None and r["margin_pct"] is None


def test_range_only_demand_needs_exact_number(db, tmp_path):
    f = tmp_path / "ideas.csv"
    f.write_text("name,typical_price_usd,keywords\nHot tub,8000,hot tub\n", encoding="utf-8")
    import_ideas(db, f, "now")
    store.put_demand(db, {"keyword": "hot tub", "monthly_volume": None, "volume_low": 10000,
                          "volume_high": 100000}, "now", "keyword_planner", "kp.csv")
    (r,) = score_all(db, TH, "now")
    assert r["status"] == "check" and any("only a range" in c for c in r["checks"])

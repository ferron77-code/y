# High Ticket — Phase 1: supplier-intelligence dataset

Your own version of the asset behind Supplier HQ: a searchable SQLite dataset of
suppliers for **$1,000+ products**, where every value points to the page it came
from, rebuilt and refreshed on your schedule. Built from the Spidra Python guide
(search → dedupe → select → map → scrape → verify → SQLite), adapted to
high-ticket categories.

Saunas and cold plunges are the first two query sets, to prove the pipeline.
They are not the limit: every other $1,000+ category is a new block in
`query_sets.toml` (golf simulators and massage chairs are already there,
switched off).

## What it does

| Step | What happens | Spidra cost |
| --- | --- | --- |
| Search | 8 queries per category, US-first, marketplaces and big-box retailers excluded | 1 credit per 10 results |
| Dedupe | One candidate per supplier domain; listicles, articles, government pages flagged | free |
| Select | A rule, not hand-picking: 12 suppliers, most-found first, never a flagged domain | free |
| Map | Find each site's contact page, its **dealer-program page** and its **affiliate-program page** | 1 credit per site |
| Extract | One schema per page: name, offering, address, city, region, country, dealer-program and affiliate-program text (quoted), business type, product categories | 2 credits per page |
| Verify | Every value checked against its page text: `found` / `partial` / `not_found` | 1 credit per page |
| Store | SQLite with full-text search, each category's retail price band, first/last seen | free |

Worst case for a first run of one category: **172 credits** (12 suppliers × 4
pages); most sites lack one of those pages, so real runs cost less (saunas read
28 pages, not 48). Spidra's free plan starts with 300. Run `estimate <set>`
before you spend; a run also stops before reading pages if the account can't
cover them, and `--resume` continues once credits are added.

Each supplier gets a **partner model**: `dealer`, `affiliate`, `both`, or
`unknown` (the pages read didn't say — not proof there is no program). Dealer
terms are the model in the brief; affiliate-only brands are kept and labelled
so you can approach them differently.

**Not collected, on purpose:** prices, MAP, margins, certifications and minimum
orders (they change fast and belong to a human check — Phase 3), and any
person's name, email or phone number. A field the page doesn't state is `null`,
never a guess.

**Price band:** each category's retail range is set by hand in
`query_sets.toml`, not scraped. The starting bands come from creator claims in
the brief and conflict in places — check them against live listings.
`search` filters on the `$1,000` floor from `settings.toml` by default.

## Set up (once, on your computer or a small server)

Needs Python 3.11 or newer.

```bash
cd highticket
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # then put your Spidra key in .env
python -m pytest -q                  # 23 offline tests, no key, no credits
```

The key goes in `.env`, which git ignores. Never put it in code or a commit.
Get one at app.spidra.io.

## Use it

```bash
python -m supplier_intel sets                 # categories, price bands, what's stored
python -m supplier_intel estimate saunas      # worst-case credits, spends nothing
python -m supplier_intel run saunas           # first build of one category
python -m supplier_intel run cold_plunges
python -m supplier_intel search infrared      # $1,000+ floor applied by default
python -m supplier_intel search plunge --country US --min-price 3000
python -m supplier_intel show example.com     # every field, its page, its verdict
python -m supplier_intel export suppliers.csv
python -m supplier_intel runs                 # what each run did and cost
```

If a run stops part-way, re-run it with `--resume <run_id>`: finished stages are
reused, not paid for twice. Each run's raw output is in `data/runs/<run_id>/`.

### Check the results by hand

Each run writes `data/runs/<run_id>/worksheet.csv`: every value that wasn't
found word-for-word on its page, plus a random 20% of the ones that were, each
with the link to open. Fill in `verified` (yes / no / fixed) and `notes`, then:

```bash
python -m supplier_intel import-review data/runs/<run_id>/worksheet.csv
```

The run summary also says which seed brands from the brief (Clearlight,
Sunlighten, Plunge…) search turned up. If a brand you want is missing, check its
real site and add the domain to `pin_domains`; to drop a wrong pick, use
`block_domains`. Both are re-applied on every run.

## Refresh on a schedule

Supplier data goes stale, so the refresh matters as much as the first build.
`refresh --all` re-checks every supplier already stored in every enabled
category, adds up to 4 newly found ones per category, and reports what changed,
what's unreachable, and what dropped out of search (`data/runs/<run_id>/summary.json`).
`first_seen` survives every refresh; a supplier that stops appearing keeps an
old `last_found_by_search`.

Monthly is a sensible start (SupplierFlow re-checks on a 90-day cycle).

**Mac / Linux (cron)** — `crontab -e`, then add (6:15 am on the 1st):

```
15 6 1 * * /full/path/to/highticket/scripts/refresh.sh
```

**Windows (Task Scheduler)** — in PowerShell:

```powershell
schtasks /Create /SC MONTHLY /D 1 /ST 06:15 /TN "HighTicket refresh" `
  /TR "powershell -ExecutionPolicy Bypass -File C:\full\path\to\highticket\scripts\refresh.ps1"
```

Logs go to `data/logs/`. The computer has to be on at that time; a small
always-on server or VPS avoids that.

## Add a category

Copy a block in `query_sets.toml`, give it 8 queries that vary the product term
and the angle (manufacturer, made in USA, dealer program, wholesale, commercial,
one Canada query), set its price band and source, set `enabled = true`, then
`estimate` and `run` it. Settings that Phase 2 will use — the $1,000 floor,
30,000/month demand, 20% margin, MAP enforcement required, seasonality 2× —
are already in `settings.toml`.

## Files

```
settings.toml          thresholds, exclusions, pipeline sizes
query_sets.toml        one block per $1,000+ category
supplier_intel/
  discover.py          search, one-domain-per-supplier, flags
  select_suppliers.py  the selection rule, pins and blocks
  pages.py             map, pick home / contact / dealer pages
  extract.py           the one schema and the batch scrape
  merge.py             one record per supplier, source per field, country codes
  ground.py            check every value against its page; review worksheet
  store.py             SQLite, full-text search, price-floor filter, diffs
  pipeline.py          the run and the refresh, resumable
  cli.py               the commands above
scripts/refresh.sh, refresh.ps1   scheduled refresh
tests/                 offline tests against a fake Spidra
```

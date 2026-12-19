# High Ticket — supplier dataset, product finder and HQ app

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
python -m pytest -q                  # offline tests, no key, no credits, no key, no credits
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

## Phase 2: the product finder

Finds products that **retail at $1,000+** in any category and judges each one
against your rules in `settings.toml` (price floor $1,000; 30,000 searches a
month; trend not falling; seasonality flagged; margin 20%+; MAP enforcement
required). It uses no Spidra credits.

Three inputs, each from the right place:

| Input | Comes from | Why there |
| --- | --- | --- |
| Product ideas, retail price + link, keywords, brands | The research prompt in a Claude Project (`prompts/product_research_project.md`) | Brook's 9-product GPT, rebuilt for a broad $1,000+ sweep |
| Search numbers, trend, seasonality | A **Google Keyword Planner** export (or Semrush) | AI tools can't give reliable search volumes, so the prompt is told never to |
| Dealer cost / margin and MAP | You, from a brand's dealer price list or quote (`templates/verification_template.csv`) | Never scraped or guessed |

```bash
# 1. Paste prompts/product_research_project.md into a Claude Project (web search on),
#    say "Sweep" or "Category: <anything>", save the answer as ideas.md
python -m product_finder import-ideas ideas.md

# 2. Get the keyword list, paste it into Google Keyword Planner
#    ("Get search volume and forecasts"), download the CSV
python -m product_finder keywords --missing
python -m product_finder import-demand "Keyword Stats 2026-12-06.csv"

# 3. Score and read the scorecard
python -m product_finder report        # data/exports/product-scorecard.html and .csv

# 4. As brands send dealer price lists, record margin and MAP, then re-score
python -m product_finder import-verify verification.csv
```

Each product gets **go** (every rule passes), **check** (nothing fails, but a
number is still missing, usually margin or MAP), or **no** (a rule fails), with
every reason listed. A missing number is never filled in. The scorecard also
shows how many suppliers for that product are already in your Phase 1 dataset
and how many have a dealer program.

Keyword Planner shows ranges ("10K–100K") instead of exact numbers unless the
Google Ads account has spent; a range that straddles 30,000 is marked **check**,
not passed.

## High Ticket HQ: the app

One local web app over the same database, covering what Supplier HQ sells:
a supplier database, a distributor database (with dealer margin, pricing and
contacts per supplier), search demand per product, a product explorer by niche,
and a drag-and-drop outreach board. It works on a phone. All code is written
from scratch; the data comes from your own scrapes, public pages and research.

```
python -m hq serve            # prints a link like http://127.0.0.1:8765/?key=...
python -m hq serve --lan      # same, but a phone on the same Wi-Fi can open it
```

Open the printed link once; after that the page remembers the access key. With
`--lan`, anyone on that Wi-Fi who has the link can open it, so use it at home.

| Tab | What it shows |
| --- | --- |
| Suppliers | Brands and makers: dealer/affiliate program, location, categories, verified margin and MAP, contacts, board stage. Tap one for the full record: scraped facts with their sources, research notes, dealer terms form, contacts, outreach notes and history. |
| Distributors | Businesses that sell to stores: distributors, wholesale marketplaces, retailers with a trade program. |
| Product explorer | Every product by niche: price and range (linked to its source), searches per month with a 12-month line, trend, seasonal peak months, margin, MAP, suppliers, complementary products, go/check/no with reasons. |
| Outreach board | To contact → Contacted → Replied → Applied → Approved / Not a fit. Drag by the dotted handle (on a phone: hold and drag; the board scrolls at the edges). Tap a card for next step, due date, notes and a log. |

Adding data:

```
python -m hq import-research research/suppliers-2026-12-19.csv   # brands/distributors from research
python -m hq import-terms terms.csv        # templates/terms_template.csv: margin, pricing, MAP, minimums
python -m hq import-contacts contacts.csv  # templates/contacts_template.csv
python -m hq board                         # the board in the terminal; also add/move/remove
```

Rules the app enforces:

- **Research never overwrites a scrape.** A research row for a supplier already
  scraped is kept as a note beside it, with its source link. New suppliers from
  research are marked "from research", and the scheduled refresh does **not**
  spend Spidra credits on them. To have one scraped, add it to `pin_domains` in
  `query_sets.toml` (about 13 credits each).
- **Margin, dealer pricing and MAP come from a person** (a price list, a dealer
  agreement, a rep's email), with a source. Nothing is scraped or estimated.
- **Contacts are entered by hand, never scraped.** A shared inbox (sales@,
  dealers@, info@) is accepted. An address that looks like a person's is refused
  unless it is entered as a person with a source (their card, their reply).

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
product_finder/        Phase 2: import ideas, keyword exports and verifications; score; report
hq/                    the HQ app: tables, imports, views, web server, static/app.html
research/              research files: product ideas, suppliers and distributors, with sources
prompts/               the product-research prompt for a Claude Project
templates/             blank ideas, verification, terms and contacts CSVs
tests/                 offline tests (fake Spidra, fake keyword exports)
```

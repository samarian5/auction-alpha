# Auction Alpha

Evidence-based auction arbitrage engine for European industrial and liquidation
auctions. It discovers lots, identifies the exact products inside them, values
them from tiered market evidence, computes landed cost and a conservative
**maximum hammer bid**, and publishes a static dashboard — on a schedule, from
GitHub Actions.

**Live dashboard:** https://samarian5.github.io/auction-alpha/

> The dashboard is a decision aid, not a bidding bot. It never places bids, and
> it refuses to mark a lot actionable without transaction evidence.

## What it actually does

```
TBA category pages ──► lots (JSONL snapshots)
                          │
lot text ──► brand / MPN / quantity / condition identification
                          │
evidence ──► sales · buyback quotes · asking prices · retail anchors
                          │
             weighted quantiles ──► five price views (never summed)
                          │
     landed cost ──► net proceeds ──► max bid solver ──► hard gates
                          │
                 docs/data/opportunities.json ──► static dashboard
```

Every number carries its evidence ids, sample size, seller count, freshness and
the config version that produced it. Money is integer cents end to end.

### Statuses

| Status | Meaning |
|---|---|
| `ACTIONABLE` | Every hard gate passed: confirmed evidence, ≥5 comps from ≥3 sellers, profit ≥ €75, ROI ≥ 50%, next bid ≤ ceiling. |
| `VALUED` | Priced, but one or more gates fail (usually only asking-price evidence). |
| `WATCHING` | The next valid bid already exceeds the ceiling. |
| `NEEDS_REVIEW` | Identification or decomposition is uncertain (mixed lots, unknown products). |
| `DISCOVERY` | Identified product, but no market evidence yet. Hidden by default. |
| `REJECTED` | Valued and unattractive at the current bid. |

A score is a ranking device, never a probability, and no score can override a
failed gate.

### Evidence tiers

1. Executable buyer offer / buyback quote
2. Verified comparable transactions
3. Historical hammer prices (wholesale, uplifted for retail)
4. Active asking prices (discounted 12%, capped at 40% confidence)
5. Retail replacement offers (inferred resale at a condition-specific ratio, capped at 30%)
6. Salvage quotes
7. Model-only estimate (never enough to bid)

Active asks and retail anchors are **never** treated as sold prices.

## Quick start

```bash
git clone https://github.com/samarian5/auction-alpha && cd auction-alpha
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python -m auction_alpha.cli demo        # synthetic end-to-end, writes docs/data/
python -m auction_alpha.cli run --pages 1 --details 40 --retail
python -m auction_alpha.cli serve       # API + dashboard at :8000
```

Dashboard only (no server):

```bash
cd docs && python -m http.server 8080
```

## CLI

| Command | Purpose |
|---|---|
| `scan --all --max-auctions 500 --auction-pages 1` | Discover **every live auction** (not just target categories) and snapshot every lot |
| `scan --pages 1 --details 40` | Discover lots from the configured category targets |
| `ebay --queries "Fluke 179|..."` | Fetch active asks (Browse API when configured) |
| `retail --queries "Makita DGA452Z"` | Fetch distributor replacement anchors |
| `evaluate` | Value every lot, rebuild SQLite + `docs/data/opportunities.json` |
| `run --retail --ebay` | scan → evidence → evaluate (what Actions runs) |
| `stats` | Row counts from SQLite |
| `serve` | Read-only FastAPI + static dashboard |
| `demo` | Synthetic dataset for tests and first run |

### Full-catalog discovery

By default `scan` walks the curated `category_targets` list, which is cheap but
blind to everything outside it. `--all` switches to full enumeration:

1. `GET /en/auctions?page=N` → every live auction (`allAuctionsListing.initialPage`,
   `items` + `totalCount`), until `--max-auctions` or the end.
2. For each auction: `GET /en/a/<slug>?page=N` → that auction's lots
   (`auctionListing.initialPage`), up to `--auction-pages` pages per auction.
3. Target categories are still walked as a safety net unless `--no-categories`.

Lots are deduplicated by `displayId` and by `external_id` across the three
mirrored hosts, so the same lot listed on Troostwijk, Surplex and Vavato is kept
once. Use `--all-regions` to keep lots outside the configured collection
countries and `--max-bid N` to drop lots already above your budget.

The nightly `scan-full` workflow does this automatically for the whole catalog
(`--all --all-regions --max-auctions 500 --auction-pages 2`, ~90 min timeout);
`scan` still runs every three hours for the fast targeted pass.

## Data sources and the rules they impose

| Source | Access | Used as |
|---|---|---|
| Troostwijk / Surplex / Vavato | Server-rendered category + auction pages; `robots.txt` disallows `*/search*`, so the adapter never calls search | Lot discovery, bids, closing times, terms |
| eBay Germany | HTML search is disallowed by `robots.txt`; the adapter refuses it | — |
| eBay Browse API | Official OAuth client-credentials, free tier | Active asks (tier 4) |
| Reichelt | `robots.txt` allows product pages (except `/api`) | Retail replacement anchors (tier 5) |
| Manual comps / quotes | `data/seed/*.csv` | Verified sales (tier 2), buyback quotes (tier 1) |

The crawler identifies itself, waits ≥1 s per host, caches responses, and stops
on robots denial. It does not log in, solve captchas, or rotate proxies. If a
source blocks, the run records the failure and confidence drops — the engine
does not silently reuse stale prices.

### Enable eBay evidence

Create a free eBay developer application, then add repository secrets:

```
EBAY_CLIENT_ID
EBAY_CLIENT_SECRET
```

Without them the pipeline simply records no eBay evidence.

## Adding real evidence (the highest-leverage step)

`data/seed/comps.csv` — verified sales. This is what turns `VALUED` into
`ACTIONABLE`.

```csv
date,mpn,brand,title,price_eur,condition,country,seller,url,verified,note
2026-11-18,6ES7214-1AG40-0XB0,Siemens,S7-1200 CPU 1214C,265,used_tested,de,dealer-a,https://...,true,invoice on file
```

`data/seed/quotes.csv` — executable buyback quotes (tier 1):

```csv
date,mpn,brand,buyer,price_eur,quantity,condition,expires,url,verified,note
2026-11-20,6ES7214-1AG40-0XB0,Siemens,Radwell,180,4,used_tested,2026-12-20,https://...,true,written offer
```

`data/seed/lot_items.csv` — manual corrections to lot decomposition:

```csv
lot_id,mpn,brand,family,quantity,condition,category
troostwijk:A1-53350-5,6ES7214-1AG40-0XB0,Siemens,S7-1200,4,used_untested,industrial_automation
```

Use exact MPNs. Never merge variant suffixes (`...-0XB0` ≠ `...-0XB1`).

## Configuration

| File | Controls |
|---|---|
| `config/settings.yaml` | ROI/profit gates, fees, shipping, logistics, VAT, FX, scoring weights |
| `config/sources.yaml` | Enabled auction hosts, eBay, manual CSV paths |
| `config/targets.yaml` | Search terms and category targets |

Defaults are deliberately conservative: 50% target ROI, €75 minimum profit,
18% buyer's premium, 0% recoverable-VAT assumption for a VAT-registered
reseller, €25 inbound base. Change them to match your own accounting.

## GitHub Actions

| Workflow | Schedule | What it does |
|---|---|---|
| `ci.yml` | push / PR | 22 unit tests + synthetic demo smoke test |
| `scan.yml` | every 3 hours + manual | targeted scan → evidence → evaluate → commit → Pages |
| `scan-full.yml` | daily 03:00 UTC + manual | **full-catalog** scan (every auction) → evidence → evaluate → commit |
| `prune.yml` | monthly | drop snapshot files older than 6 months |

`scan.yml` appends only new or changed lots (deduplicated by `lot_id` +
`raw_hash`), commits `data/` and `docs/`, and GitHub Pages serves `docs/`.
Scheduled workflows are disabled by GitHub after 60 days without repository
activity; the manual dispatch button restarts them.

## Architecture

```
auction_alpha/
  ingest/       robots-aware HTTP client, TBA adapter (3 hosts, one surface)
  identify.py   brand dictionary, MPN/quantity/condition extraction
  evidence/     matching weights, manual CSV, eBay HTML + Browse API, retail
  valuation.py  tiered price views, confidence caps
  liquidity.py  sell-through forecast
  finance.py    landed cost, net proceeds, bid-ceiling solver
  scoring.py    ranking score + hard gates
  pipeline.py   lot → opportunity
  runner.py     scan / evidence / evaluate orchestration
  store.py      append-only JSONL → SQLite
  report.py     dashboard payload + digest
  api.py        read-only FastAPI
docs/           static dashboard (vanilla JS, no build step)
data/           snapshots, observations, seed evidence, SQLite (gitignored)
```

## Worked example (enforced by tests)

10 units × €120, 80% sold in 90 days, 15% fees, €10 shipping per sold unit,
€20 residual on unsold, €60 risk reserve, €80 inbound, 18% premium, 0% VAT:

| | |
|---|---:|
| Net proceeds | €716.00 |
| Bid €150 → landed cost | €257.00 |
| Expected profit | €459.00 |
| ROI | 178.6% |
| Max bid at 50% target ROI | €336.72 (rounded down to the increment) |

## Limitations

- eBay sold/completed data is not available without a signed-in session, so
  automatic `CONFIRMED_SALE` evidence is limited to imports and quotes.
- TBA search endpoints are off-limits by policy; discovery relies on category
  and auction pages, so coverage is broad but not keyword-exhaustive.
- Retail anchors are a starting point, not a resale price; they are capped at
  30% confidence and can never make a lot actionable.
- Condition is inferred from text unless a human reviews the lot. Untested
  industrial electronics carry real defect risk.
- VAT, duty and Hungarian accounting treatment must be confirmed with an
  accountant; the defaults are illustrative, not advice.

## Legal

Personal research tool. It respects `robots.txt`, rate limits, and each source's
terms; it does not bypass authentication or anti-bot controls. Scraped
descriptions are untrusted input. Verify marketplace terms, image rights and
tax obligations before commercial use. No warranty; no financial advice.

MIT licensed.

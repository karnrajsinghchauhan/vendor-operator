# Q-Comm Shelf Guard (vendor-operator)

**Rupees found, routed and proved.** For brands selling on Blinkit, Zepto and Instamart.

Every quick-commerce analytics tool shows a brand a dashboard. Shelf Guard hands them a statement:

> ₹1,30,790 found in 1 day: ₹1,09,290 of lost sales across 4 stockouts (₹32,787 of it the brand's own gross margin), plus an estimated ₹21,500 a day of ad budget exposed to out-of-stock dark stores.

Every stockout gets a rupee figure, a **cause**, an **owner** and a **next step**. Every line is sealed in a hash-chained ledger. When the next export arrives, `recheck` measures which stockouts were actually fixed and seals that too. See [`examples/rupees_found_statement.md`](examples/rupees_found_statement.md).

## Quickstart

```bash
uv sync
uv run shelfguard demo                 # simulated brand, end to end -> shelfguard-demo/statement.html
uv run shelfguard serve                # web app on http://127.0.0.1:8765
```

Or install it as a package: `uv build && pip install dist/vendor_operator-0.2.0-py3-none-any.whl`, then run `shelfguard`.

## How this differs from paid tools like Dcluttr and GobbleCube

| | Dashboard tools | Shelf Guard |
|---|---|---|
| Output | Charts of availability, share of search, ROAS (plus pricing and competitor tracking, which Shelf Guard does not do) | A ₹ statement with an owner for every line |
| Stockouts | "OOS in 9 pincodes" | **Why**: listing off, PO short-filled, demand spike, or dark-store depletion, each routed to a different team |
| Value | GMV | GMV, then brand revenue at trade price, then gross margin |
| Ads | Separate ads module | Pauses spend only in the out-of-stock city, resumes with hysteresis and a days-of-cover check (dry run until approved) |
| Data | Brand portal logins plus market-wide data from the consumer apps | Exports the brand already owns, plus public storefront data bought from data vendors. No shared logins |
| Proof | Trust the dashboard | Input files hashed and sealed before findings; recovery measured on the next export and sealed after the claim |

The pitch in one line: **"We don't sell dashboards. We find the rupees, tell you who has to fix each one, and prove it."**

**Open source, MIT licence.** Run it yourself for free. For brands that want it done for them, we run it as a service: setup, weekly exports, the statement and the recheck, walked through with your team.

## The loop: find, route, prove

```bash
# Week 1: the claim
uv run shelfguard analyze exports/week1 --brand "Acme Foods" \
  --ledger acme.jsonl --html week1.html

# Week 2: what was actually fixed
uv run shelfguard recheck exports/week2 --ledger acme.jsonl --brand "Acme Foods" --html week2.html

# Anyone, any time: has the ledger been edited?
uv run shelfguard verify acme.jsonl        # exit 0 = intact
```

The statement is split into tiers, and each one only claims what its evidence supports:

| Tier | Where it comes from |
|---|---|
| Found, not yet actioned | `analyze`: modelled from the brand's exports |
| Measured recovered | `recheck`: SKU-city back above the availability bar on the next export. The ₹ figure is labelled *modelled* (assumes the loss would have continued) |
| Verified saved | Needs the brand's ad logs or a credit note. Nothing is claimed here yet |

### `analyze` flags

| Flag | Meaning |
|---|---|
| `--window 24` | Look-back window in the export's own periods (24 for hourly, e.g. 3 for daily) |
| `--periods-per-day 24` | 24 for hourly exports, 1 for daily |
| `--max-age H` | Hours before data counts as stale (default 6 for hourly, 48 for daily). Stale data makes every ad action draft-only |
| `--mapping mapping.json` | Map the portal's column names to ours (see `templates/mapping.example.json`) |
| `--labels labels.csv` | Brand-labelled stockouts. Tunes thresholds and reports out-of-sample (leave-one-out) accuracy and recall by cause |
| `--guarantee 200000` | ₹ threshold for the month-one guarantee |
| `--ledger ledger.jsonl` | Append this run to the persistent ledger |
| `--report F.md` / `--html F.html` | Write the statement |

### Input files

One folder of CSVs; see `templates/sample_export/`.

| File | Columns |
|---|---|
| `stores.csv` | store_id, city |
| `skus.csv` | sku_id, price, *trade_price*, *unit_cost* (optional; they unlock the margin view) |
| `inventory.csv` | period, store_id, sku_id, units_on_hand, units_sold. Period is an integer index or an ISO date/time (read as IST) |
| `purchase_orders.csv` | po_id, sku_id, city, qty_ordered, qty_delivered |
| `campaigns.csv` | campaign_id, sku_id, city, daily_budget, active |
| `listings.csv` | sku_id, city, active (optional) |

### The persistent ledger

Each run starts with a **run header**. It seals four things before any finding is written:
- the SHA-256 of every input file;
- the code version (the git commit);
- the parameters;
- the time.

Then come the findings, the dry-run actions and the statement total with its proof hash. Recheck runs chain after the claim they check. Edit any old line and the chain breaks, and Shelf Guard refuses to append to it or recheck against it. A brand can confirm a statement came from their files by comparing the header's `sha256` values with `shasum -a 256 *.csv`.

## Web app

`shelfguard serve` is a small web app built only from the Python standard library.
- Upload a folder's CSVs to get the HTML statement. Upload the next export to get the recovery check.
- Every run lands in one ledger under `--data`, and the ledger can be verified or downloaded from the home page.
- It binds to `127.0.0.1` by default and refuses any other address unless you set a token (`SHELFGUARD_TOKEN` or `--token`). With a token, every request needs HTTP Basic auth with the token as the password.
- Uploads are capped at 50 MB and limited to the known file names.

```bash
docker build -t shelfguard .
docker run -p 8765:8765 -e SHELFGUARD_TOKEN=change-me -v shelfguard-data:/data shelfguard
```

## Shelf scan: the free heat-map (no brand login needed)

Availability of a brand's SKUs on Blinkit, Zepto and Instamart, location by location, from public storefront data bought through Apify actors. The platforms block direct automated access, so we do not crawl them ourselves.

```bash
export APIFY_TOKEN=...   # console.apify.com > Settings > API
uv run shelfguard scan --brand Farmley --query makhana --dry-run   # cost cap, spends nothing
uv run shelfguard scan --brand Farmley --query makhana             # live run
```

Default locations are 10 Delhi NCR areas (`--locations` to change). Each run writes `shelfscan_out/<run>/heatmap.html` + `.md` and appends to `shelfscan_out/history.csv`. Scheduled runs therefore build an availability time series. Worst-case cost for 10 locations × 3 platforms × 300 rows: about $2.17.

## How it works

| Step | Module | What it does |
|---|---|---|
| Ingest | `ingest.py` | Reads exports, maps column names, measures data freshness, validates values |
| W0 | `quality.py` | Blocks automated actions on stale or broken data. Small gaps only warn, because real exports are sparse |
| W1 | `rca.py` | Finds stockouts, values them against a trailing in-stock baseline, and classifies the cause with a fixed decision tree |
| W2 | `adguard.py` | Plans per-city ad pauses and resumes in 4 approval tiers. Exposure = budget × share of dark stores out |
| USP | `recovery.py` | Rupees-found statement: ₹ value ladder, owner, next step, guarantee, proof hash, method notes |
| Prove | `journal.py`, `recheck.py` | Persistent sealed ledger. Measured recovery on the next export |
| Calibrate | `calibrate.py` | Threshold tuning on brand labels, with honest out-of-sample accuracy |
| Product | `cli.py`, `server.py`, `htmlreport.py` | `shelfguard` command, web app, HTML statements |

## Honest limits

- Proven on our own simulator (every planted stockout classified correctly across seeds). It is not yet proven on a real brand's exports; that is the next step.
- "Measured recovered" shows a stockout was fixed. It does not show that the brand's action caused the fix. A hard ₹ claim needs a holdout or difference-in-differences comparison, which is not built yet.
- Ad exposure is an estimate until it is checked against the ad account's own logs. Ad actions are dry-run only, and nothing touches an ad account.
- Without `trade_price` and `unit_cost`, the statement shows GMV only and says so.

## Licence

MIT, see [LICENSE](LICENSE). Dcluttr, Blinkit, Zepto and Swiggy Instamart are trademarks of their owners; this project is not affiliated with any of them.

## Tests

```bash
uv run pytest --cov=vendor_operator     # CI runs this on Python 3.11, 3.12 and 3.13, gate 85%
```

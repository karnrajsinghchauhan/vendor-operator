# Q-Comm Shelf Guard (vendor-operator)

**Rupees found, routed and proved.** For brands selling on Blinkit, Zepto and Instamart.

Every quick-commerce analytics tool shows a brand a dashboard. Shelf Guard hands them a statement:

> ₹86,979 found in 1 day: ₹61,479 of lost sales across 4 stockouts, plus ₹25,500 a day of ad spend still running into out-of-stock cities.

Every stockout gets a rupee figure, a **cause**, an **owner** and a **next step**. Every line is sealed in a hash-chained ledger, so the brand can check that no number was edited afterwards. See [`examples/rupees_found_statement.md`](examples/rupees_found_statement.md).

## Why this beats Dcluttr and GobbleCube

| | Dashboard tools | Shelf Guard |
|---|---|---|
| Output | Charts of availability, share of search, ROAS | A ₹ statement with an owner for every line |
| Stockouts | "OOS in 9 pincodes" | **Why**: listing off, PO short-filled, demand spike, or dark-store depletion, each routed to a different team |
| Ads | Separate ads module | Pauses spend only in the out-of-stock city, resumes with hysteresis and a days-of-cover check (dry run until approved) |
| Data | Credential logins plus scraped market data | Exports the brand already owns. No scraping, no shared logins |
| Proof | Trust the dashboard | Proof hash per statement; recovery measured on the next export |

The pitch in one line: **"We don't sell dashboards. We find the rupees, tell you who has to fix each one, and prove it."**

Pricing: ₹75k a month for up to 50 SKUs. Month one is ₹40k if the statement finds less than ₹2L, and the guarantee check is built into the statement.

## Run it on a brand's exports

```bash
uv sync
uv run python -m vendor_operator.analyze templates/sample_export \
  --brand "Acme Foods" --report statement.md
```

| Flag | Meaning |
|---|---|
| `--window 24` | Look-back window in the export's own periods (24 for hourly, e.g. 3 for daily) |
| `--periods-per-day 24` | 24 for hourly exports, 1 for daily |
| `--mapping mapping.json` | Map the portal's column names to ours (see `templates/mapping.example.json`) |
| `--labels labels.csv` | Brand-labelled stockouts; tunes thresholds and prints a confusion matrix |
| `--guarantee 200000` | ₹ threshold for the month-one guarantee |
| `--ledger ledger.jsonl` | Append this run to a persistent, hash-chained ledger (see below) |

The full JSON result, with data-quality checks, stockouts, dry-run ad actions, calibration and the recovery statement, goes to stdout.

### Prove it: the persistent ledger

With `--ledger`, every run is appended to one JSONL file. The first entry of each run is a **run header**. It seals four things before any finding is written:
- the SHA-256 of every input CSV, plus the mapping and labels files;
- the code version (the git commit);
- the parameters;
- the time.

Then come every stockout, every dry-run action and the statement total with its proof hash. Each run chains onto the previous one. If anyone edits an old line, the chain breaks, and Shelf Guard refuses to append to that file.

The brand can check the file themselves:

```bash
uv run python -m vendor_operator.journal ledger.jsonl   # exit 0 = intact
```

To confirm a statement came from their own files, the brand compares the `sha256` values in the run header with `shasum -a 256 *.csv` on their copy of the export.

## Shelf scan: the free heat-map (no brand login needed)

Availability of a brand's SKUs on Blinkit, Zepto and Instamart, location by location, from public storefront data bought through Apify actors (the platforms block direct automated access, so we do not crawl them ourselves).

```bash
export APIFY_TOKEN=...   # console.apify.com > Settings > API
uv run python -m vendor_operator.shelfscan --brand Farmley --query makhana --dry-run   # cost cap, spends nothing
uv run python -m vendor_operator.shelfscan --brand Farmley --query makhana             # live run
```

Default locations are 10 Delhi NCR areas (`--locations` to change). Each run writes `shelfscan_out/<run>/heatmap.html` + `.md` and appends to `shelfscan_out/history.csv`, so scheduled runs build an availability time series. Worst-case cost for 10 locations x 3 platforms x 300 rows: about $2.17.

## How it works

| Step | Module | What it does |
|---|---|---|
| W0 | `quality.py` | Blocks every action on stale or broken data (actions drop to draft-only) |
| W1 | `rca.py` | Finds stockouts and classifies the cause with a fixed decision tree |
| W2 | `adguard.py` | Plans per-city ad pauses and resumes in 4 approval tiers |
| USP | `recovery.py` | Rupees-found statement: ₹, owner, next step, guarantee, proof hash |
| Ledger | `ledger.py` | Append-only, hash-chained; each action carries a rollback token |
| Journal | `journal.py` | Persists the ledger to disk; seals input hashes, code version and parameters per run; `verify` CLI |

## Honest limits

- Proven on our own simulator (320/320 planted stockouts classified correctly). It is not yet proven on a real brand's exports; that is the next step.
- "Found" is not "recovered". Recovery is claimed only after the owner acts and the next export shows availability back.
- Ad actions are dry-run only. Nothing touches an ad account.
- Lost sales use each store's in-stock baseline velocity at selling price, not margin.

## Tests

```bash
uv run pytest --cov=vendor_operator
```

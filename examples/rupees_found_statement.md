# Sample brand: rupees found

**₹130,790 found in 1 day**: ₹109,290 of lost sales across 4 stockouts, plus an estimated ₹21,500 a day of ad budget exposed to out-of-stock dark stores.

| Tier | Status |
|---|---|
| Found, not yet actioned | Everything on this page |
| Measured recovered | Run `shelfguard recheck` on the next export |
| Verified saved | Needs the brand's ad logs or a credit note; none claimed here |

## Who has to act

| SKU | City | Lost sales | Availability | Cause | Owner | Next step |
|---|---|---:|---:|---|---|---|
| sku2 | city2 | ₹66,234 | 0% | demand spike | Demand planning | Demand jumped: raise the forecast and the next PO for this city. |
| sku1 | city1 | ₹38,304 | 0% | po short supply (693 units short, fill 40%) | Supply / distributor | Short-filled PO: fix dispatch, check for fill-rate debit notes, re-plan the next PO. |
| sku0 | city0 | ₹3,069 | 0% | listing issue | Catalogue / KAM | Raise a listing ticket with the platform KAM; stock is on hand but the listing is off. |
| sku3 | city3 | ₹1,683 | 67% | dark store depletion | Platform KAM | Some dark stores ran dry while the city had stock: ask for a transfer or replenishment. |

## What the lost sales are worth

| Measure | Lost in window |
|---|---:|
| Consumer sales (GMV, at selling price) | ₹109,290 |
| Brand revenue (at trade price, ex-GST) | ₹81,968 |
| Gross margin (trade price minus unit cost) | ₹32,787 |

Coverage: trade price on 4 of 4 lines; unit cost on 4 of 4.

## Lost sales by cause

| Cause | Lost sales |
|---|---:|
| demand spike | ₹66,234 |
| po short supply | ₹38,304 |
| listing issue | ₹3,069 |
| dark store depletion | ₹1,683 |

## Ad budget exposed (estimate)

₹21,500 a day: each paused campaign's daily budget times the share of the city's dark stores out of stock now. Platforms say they stop serving ads where stock is gone, so treat this as exposure, not proven waste, until it is checked against the ad account's own logs.

## Guarantee

Threshold ₹200,000: **not met** (₹130,790 found).

## Proof

Every line above is sealed in a hash-chained ledger. Proof hash: `20a260728f1d721b73e7498c5506d690ab6f61bd769979c2bfacbeecf4b1a992` (ledger verified: yes). Re-running on the same export gives the same hash; any edited figure breaks it.

## Method

- Lost sales: each store's in-stock sell-through in the window before the stockout began (skipping the last period before onset), times the periods it was unavailable, times the selling price.
- Cause: a fixed decision tree (listing, then PO fill rate, then demand velocity, then dark-store depletion). Evidence for each line is in the JSON output.
- These figures are modelled from the brand's exports. They are not a counterfactual and carry no confidence interval yet.
- Data age: 91.25 hours (from inventory.csv file time).
- Data-quality gate failed, so every ad action is draft-only: stale: data is 91.25h old (limit 6.0h).
- Root cause checked against 4 brand labels: 100% correct out of sample (100% in sample).

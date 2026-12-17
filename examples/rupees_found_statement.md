# Sample brand: rupees found

**₹86,979 found in 1 day**: ₹61,479 of lost sales across 4 stockouts, plus ₹25,500 a day of ad spend still running into out-of-stock cities.

These are rupees found, not yet recovered. Recovery is measured on the next export, after each owner below acts.

## Who has to act

| SKU | City | Lost sales | Availability | Cause | Owner | Next step |
|---|---|---:|---:|---|---|---|
| sku1 | city1 | ₹39,672 | 0% | po short supply (693 units short, fill 40%) | Supply / distributor | Short-filled PO: fix dispatch, check for fill-rate debit notes, re-plan the next PO. |
| sku2 | city2 | ₹16,758 | 0% | demand spike | Demand planning | Demand jumped: raise the forecast and the next PO for this city. |
| sku0 | city0 | ₹3,465 | 0% | listing issue | Catalogue / KAM | Raise a listing ticket with the platform KAM; stock is on hand but the listing is off. |
| sku3 | city3 | ₹1,584 | 67% | dark store depletion | Platform KAM | Some dark stores ran dry while the city had stock: ask for a transfer or replenishment. |

## Lost sales by cause

| Cause | Lost sales |
|---|---:|
| po short supply | ₹39,672 |
| demand spike | ₹16,758 |
| listing issue | ₹3,465 |
| dark store depletion | ₹1,584 |

## Guarantee

Threshold ₹200,000: **not met** (₹86,979 found).

## Proof

Every line above is sealed in a hash-chained ledger. Proof hash: `700a1344e4d29aa90f8463a4c12c018148ecc1eba9d9b8a40987d9928642a19b` (ledger verified: yes). Re-running on the same export gives the same hash; any edited figure breaks it.

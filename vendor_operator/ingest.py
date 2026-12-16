"""Load brand exports (CSV) into a Dataset, and write Datasets out as CSV.

Real portal exports use their own column names, so each file accepts a
mapping {canonical_column: column_in_the_file}. Periods may be integers
(hour/day index) or sortable text such as ISO dates.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Callable

from .models import Campaign, Dataset, Listing, PurchaseOrder, Sku, Snapshot, Store

SCHEMA: dict[str, tuple[str, ...]] = {
    "stores": ("store_id", "city"),
    "skus": ("sku_id", "price"),
    "listings": ("sku_id", "city", "active"),
    "purchase_orders": ("po_id", "sku_id", "city", "qty_ordered", "qty_delivered"),
    "inventory": ("period", "store_id", "sku_id", "units_on_hand", "units_sold"),
    "campaigns": ("campaign_id", "sku_id", "city", "daily_budget", "active"),
}
OPTIONAL = {"listings"}
TRUE, FALSE = {"true", "1", "yes", "y", "active"}, {"false", "0", "no", "n", "inactive"}


class IngestError(ValueError):
    pass


def _bool(text: str) -> bool:
    low = text.strip().lower()
    if low in TRUE:
        return True
    if low in FALSE:
        return False
    raise ValueError(f"not a yes/no value: {text!r}")


def _read(folder: Path, name: str, mapping: dict[str, str]) -> list[dict[str, str]]:
    path = folder / f"{name}.csv"
    if not path.exists():
        if name in OPTIONAL:
            return []
        raise IngestError(f"{path.name}: file not found in {folder}")
    with path.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = set(reader.fieldnames or ())
        cols = {c: mapping.get(c, c) for c in SCHEMA[name]}
        for canonical, actual in cols.items():
            if actual not in header:
                raise IngestError(f"{path.name}: missing column '{actual}' (for {canonical})")
        return [{c: (row[a] or "").strip() for c, a in cols.items()} for row in reader]


def _parse(rows: list[dict[str, str]], name: str, build: Callable[[dict[str, str]], object]) -> list:
    out = []
    for line, row in enumerate(rows, start=2):
        try:
            out.append(build(row))
        except (ValueError, TypeError) as exc:
            raise IngestError(f"{name}.csv line {line}: {exc}") from exc
    return out


def _period_index(values: list[str]) -> dict[str, int]:
    unique = set(values)
    try:
        ordered = sorted(unique, key=int)
    except ValueError:
        ordered = sorted(unique)
    if all(v.lstrip("-").isdigit() for v in unique) and ordered and int(ordered[0]) == 0:
        return {v: int(v) for v in unique}
    return {v: i for i, v in enumerate(ordered)}


def load_csv(folder: str | Path, mapping: dict[str, dict[str, str]] | None = None) -> Dataset:
    folder, mapping = Path(folder), mapping or {}
    raw = {name: _read(folder, name, mapping.get(name, {})) for name in SCHEMA}
    periods = _period_index([r["period"] for r in raw["inventory"]])

    stores = _parse(raw["stores"], "stores", lambda r: Store(r["store_id"], r["city"]))
    skus = _parse(raw["skus"], "skus", lambda r: Sku(r["sku_id"], float(r["price"])))
    listings = _parse(raw["listings"], "listings",
                      lambda r: Listing(r["sku_id"], r["city"], _bool(r["active"])))
    pos = _parse(raw["purchase_orders"], "purchase_orders",
                 lambda r: PurchaseOrder(r["po_id"], r["sku_id"], r["city"],
                                         int(float(r["qty_ordered"])), int(float(r["qty_delivered"]))))
    snaps = _parse(raw["inventory"], "inventory",
                   lambda r: Snapshot(periods[r["period"]], r["store_id"], r["sku_id"],
                                      int(float(r["units_on_hand"])), int(float(r["units_sold"]))))
    campaigns = _parse(raw["campaigns"], "campaigns",
                       lambda r: Campaign(r["campaign_id"], r["sku_id"], r["city"],
                                          float(r["daily_budget"]), _bool(r["active"])))
    return Dataset(stores=tuple(stores), skus=tuple(skus), listings=tuple(listings),
                   purchase_orders=tuple(pos), snapshots=tuple(snaps), campaigns=tuple(campaigns),
                   hours=len(periods))


def export_csv(ds: Dataset, folder: str | Path) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = {
        "stores": [(s.store_id, s.city) for s in ds.stores],
        "skus": [(k.sku_id, k.price) for k in ds.skus],
        "listings": [(l.sku_id, l.city, l.active) for l in ds.listings],
        "purchase_orders": [(p.po_id, p.sku_id, p.city, p.qty_ordered, p.qty_delivered)
                            for p in ds.purchase_orders],
        "inventory": [(s.hour, s.store_id, s.sku_id, s.units_on_hand, s.units_sold)
                      for s in ds.snapshots],
        "campaigns": [(c.campaign_id, c.sku_id, c.city, c.daily_budget, c.active)
                      for c in ds.campaigns],
    }
    for name, data in rows.items():
        with (folder / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(SCHEMA[name])
            writer.writerows(data)

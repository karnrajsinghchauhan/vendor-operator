"""Load brand exports (CSV) into a Dataset, and write Datasets out as CSV.

Real portal exports use their own column names, so each file accepts a
mapping {canonical_column: column_in_the_file}. Periods may be integers
(hour/day index) or sortable text such as ISO dates.

Optional columns: skus.csv may carry trade_price (what the platform pays the
brand, ex-GST) and unit_cost (COGS); both feed the margin view of lost sales.

Freshness: if the last period is an ISO date/time, data age is measured from
it (times without a zone are read as IST). Otherwise the age of inventory.csv
on disk is used, and the statement says so.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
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
OPTIONAL_COLUMNS: dict[str, tuple[str, ...]] = {"skus": ("trade_price", "unit_cost")}
IST = timezone(timedelta(hours=5, minutes=30))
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
        for c in OPTIONAL_COLUMNS.get(name, ()):
            if mapping.get(c, c) in header:
                cols[c] = mapping.get(c, c)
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


def _optional_float(text: str | None) -> float | None:
    if text is None or not text.strip():
        return None
    value = float(text)
    if value < 0:
        raise ValueError(f"negative amount: {text!r}")
    return value


def _sku(r: dict[str, str]) -> Sku:
    price = float(r["price"])
    if price < 0:
        raise ValueError(f"negative price: {r['price']!r}")
    return Sku(r["sku_id"], price, _optional_float(r.get("trade_price")),
               _optional_float(r.get("unit_cost")))


def _freshness(last_period: str | None, inventory: Path, now: datetime) -> tuple[float, str]:
    if last_period:
        try:
            ts = datetime.fromisoformat(last_period)
        except ValueError:
            ts = None
        if ts is not None:
            ts = ts if ts.tzinfo else ts.replace(tzinfo=IST)
            return max(0.0, round((now - ts).total_seconds() / 3600, 2)), f"last period {last_period}"
    mtime = datetime.fromtimestamp(inventory.stat().st_mtime, tz=timezone.utc)
    return max(0.0, round((now - mtime).total_seconds() / 3600, 2)), "inventory.csv file time"


def load_csv(folder: str | Path, mapping: dict[str, dict[str, str]] | None = None,
             now: datetime | None = None) -> Dataset:
    folder, mapping = Path(folder), mapping or {}
    raw = {name: _read(folder, name, mapping.get(name, {})) for name in SCHEMA}
    if not raw["inventory"]:
        raise IngestError("inventory.csv: no rows")
    periods = _period_index([r["period"] for r in raw["inventory"]])
    last_label = max(periods, key=periods.get)
    age, source = _freshness(last_label, folder / "inventory.csv", now or datetime.now(timezone.utc))

    stores = _parse(raw["stores"], "stores", lambda r: Store(r["store_id"], r["city"]))
    skus = _parse(raw["skus"], "skus", _sku)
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
                   hours=max(periods.values()) + 1, data_age_hours=age, freshness_source=source)


def _blank(value: float | None) -> str | float:
    return "" if value is None else value


def export_csv(ds: Dataset, folder: str | Path) -> None:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    rows = {
        "stores": [(s.store_id, s.city) for s in ds.stores],
        "skus": [(k.sku_id, k.price, _blank(k.trade_price), _blank(k.unit_cost)) for k in ds.skus],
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
            writer.writerow(SCHEMA[name] + OPTIONAL_COLUMNS.get(name, ()))
            writer.writerows(data)

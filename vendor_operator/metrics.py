"""Semantic-layer stand-in: every workflow reads metrics from here, never raw rows."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .models import Dataset, Snapshot

Key = tuple[str, str]  # (sku_id, city)


@dataclass(frozen=True)
class CityView:
    """All store-hour rows for one SKU in one city, plus its context."""

    rows: tuple[Snapshot, ...]
    store_count: int
    listing_active: bool
    fill_rate: float
    price: float


def index(ds: Dataset) -> dict[Key, CityView]:
    city_of = {s.store_id: s.city for s in ds.stores}
    stores_in = defaultdict(int)
    for s in ds.stores:
        stores_in[s.city] += 1
    price = {k.sku_id: k.price for k in ds.skus}
    active = {(l.sku_id, l.city): l.active for l in ds.listings}
    fill: dict[Key, list[int]] = defaultdict(lambda: [0, 0])
    for po in ds.purchase_orders:
        fill[(po.sku_id, po.city)][0] += po.qty_ordered
        fill[(po.sku_id, po.city)][1] += po.qty_delivered

    grouped: dict[Key, list[Snapshot]] = defaultdict(list)
    for snap in ds.snapshots:
        city = city_of.get(snap.store_id)
        if city is not None and snap.sku_id in price:
            grouped[(snap.sku_id, city)].append(snap)

    return {
        key: CityView(
            rows=tuple(rows),
            store_count=stores_in[key[1]],
            listing_active=active.get(key, True),
            fill_rate=(fill[key][1] / fill[key][0]) if fill[key][0] else 1.0,
            price=price[key[0]],
        )
        for key, rows in grouped.items()
    }


def available(view: CityView, snap: Snapshot) -> bool:
    return view.listing_active and snap.in_stock


def osa(view: CityView, start: int, end: int) -> float:
    rows = [r for r in view.rows if start <= r.hour < end]
    return sum(available(view, r) for r in rows) / len(rows) if rows else 1.0


def in_stock_rate(view: CityView, start: int, end: int) -> float | None:
    """Mean units sold per in-stock store-hour; None if never in stock."""
    rows = [r for r in view.rows if start <= r.hour < end and available(view, r)]
    return sum(r.units_sold for r in rows) / len(rows) if rows else None


def store_baselines(view: CityView, start: int, end: int) -> dict[str, float]:
    """Mean units sold per in-stock period, per store, over periods [start, end)."""
    by_store: dict[str, list[int]] = defaultdict(list)
    for r in view.rows:
        if start <= r.hour < end and r.in_stock:
            by_store[r.store_id].append(r.units_sold)
    return {s: sum(v) / len(v) for s, v in by_store.items() if v}


def days_of_cover(view: CityView, hour: int, periods_per_day: float) -> float:
    """City stock on hand at `hour` divided by in-stock daily sell-through so far."""
    if periods_per_day <= 0:
        raise ValueError("periods_per_day must be positive")
    if not view.listing_active:
        return 0.0
    on_hand = sum(r.units_on_hand for r in view.rows if r.hour == hour)
    daily = sum(store_baselines(view, 0, hour + 1).values()) * periods_per_day
    return on_hand / daily if daily else float("inf")

"""Synthetic quick-commerce data with planted, labelled stockout causes.

Real Blinkit/Zepto vendor exports are not available yet, so the workflows are
proven on a simulator whose ground truth is known. Each planted cause mimics
the signal a vendor would actually see:

- listing_issue: stock on hand, but the listing is inactive in that city
- po_short_supply: the city's last PO was short-filled and every store ran dry
- demand_spike: demand jumped ~6x and stores sold out without a supply fault
- dark_store_depletion: a minority of stores ran dry while the city was fine
"""

from __future__ import annotations

import math
import random

from .models import (Campaign, Cause, Dataset, Listing, PurchaseOrder, Sku,
                     Snapshot, Store)

RESTOCK_BELOW = 15
SPIKE_MULTIPLIER = 6
SPIKE_STOCK_CAP = 30


def _poisson(rng: random.Random, lam: float) -> int:
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _plant(skus: list[Sku], cities: list[str]) -> dict[tuple[str, str], Cause]:
    causes = list(Cause)
    return {(skus[i].sku_id, cities[i % len(cities)]): c for i, c in enumerate(causes)}


def _store_series(rng, hours, start_stock, rate, cause, is_target_store):
    """Yield (on_hand, sold) per hour for one store x SKU."""
    on_hand = start_stock
    po_stop, spike_at, deplete_at = int(hours * 0.3), int(hours * 0.4), int(hours * 0.55)
    for hour in range(hours):
        restock = True
        hour_rate = rate
        if cause == Cause.PO_SHORT_SUPPLY and hour >= po_stop:
            on_hand = 0 if hour == po_stop else on_hand
            restock = False
        elif cause == Cause.DEMAND_SPIKE and hour >= spike_at:
            on_hand = min(on_hand, SPIKE_STOCK_CAP) if hour == spike_at else on_hand
            hour_rate, restock = rate * SPIKE_MULTIPLIER, False
        elif cause == Cause.DARK_STORE_DEPLETION and is_target_store and hour >= deplete_at:
            on_hand, restock = 0, False
        if restock and on_hand <= RESTOCK_BELOW:
            on_hand = start_stock
        sold = min(on_hand, _poisson(rng, hour_rate))
        yield on_hand, sold
        on_hand -= sold


def generate(n_cities: int, stores_per_city: int, n_skus: int, hours: int,
             seed: int) -> tuple[Dataset, dict[tuple[str, str], Cause]]:
    if n_skus < len(Cause) or stores_per_city < 3 or n_cities < 1 or hours < 24:
        raise ValueError("need >=4 SKUs, >=3 stores per city, >=1 city and >=24 hours")
    rng = random.Random(seed)
    cities = [f"city{c}" for c in range(n_cities)]
    stores = tuple(Store(f"{city}-s{s}", city) for city in cities for s in range(stores_per_city))
    skus = [Sku(f"sku{k}", float(rng.choice((49, 99, 149, 249, 399)))) for k in range(n_skus)]
    truth = _plant(skus, cities)
    depleted_per_city = math.ceil(stores_per_city / 3)

    snapshots, listings, pos, campaigns = [], [], [], []
    for sku in skus:
        sku_rate = rng.uniform(0.2, 0.8)
        for city in cities:
            cause = truth.get((sku.sku_id, city))
            listings.append(Listing(sku.sku_id, city, cause != Cause.LISTING_ISSUE))
            ordered = rng.randint(500, 2000)
            delivered = int(ordered * 0.4) if cause == Cause.PO_SHORT_SUPPLY else int(ordered * rng.uniform(0.92, 1.0))
            pos.append(PurchaseOrder(f"po-{sku.sku_id}-{city}", sku.sku_id, city, ordered, delivered))
            campaigns.append(Campaign(f"cmp-{sku.sku_id}-{city}", sku.sku_id, city,
                                      float(rng.choice((2000, 3500, 6000, 8000))), True))
            city_stores = [s for s in stores if s.city == city]
            for idx, store in enumerate(city_stores):
                rate = sku_rate * rng.uniform(0.8, 1.2)
                series = _store_series(rng, hours, rng.randint(60, 120), rate, cause,
                                       idx < depleted_per_city)
                snapshots.extend(Snapshot(h, store.store_id, sku.sku_id, oh, sold)
                                 for h, (oh, sold) in enumerate(series))

    dataset = Dataset(stores=stores, skus=tuple(skus), listings=tuple(listings),
                      purchase_orders=tuple(pos), snapshots=tuple(snapshots),
                      campaigns=tuple(campaigns), hours=hours)
    return dataset, truth

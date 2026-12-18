"""Immutable domain records shared by every workflow."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Cause(str, Enum):
    LISTING_ISSUE = "listing_issue"
    PO_SHORT_SUPPLY = "po_short_supply"
    DEMAND_SPIKE = "demand_spike"
    DARK_STORE_DEPLETION = "dark_store_depletion"


class Tier(int, Enum):
    READ_ONLY = 0
    AUTO = 1
    APPROVAL = 2
    DRAFT_ONLY = 3


@dataclass(frozen=True)
class Store:
    store_id: str
    city: str


@dataclass(frozen=True)
class Sku:
    sku_id: str
    price: float  # consumer selling price (GMV per unit)
    trade_price: float | None = None  # what the platform pays the brand, ex-GST
    unit_cost: float | None = None  # brand's landed cost (COGS) per unit


@dataclass(frozen=True)
class Listing:
    sku_id: str
    city: str
    active: bool


@dataclass(frozen=True)
class PurchaseOrder:
    po_id: str
    sku_id: str
    city: str
    qty_ordered: int
    qty_delivered: int

    @property
    def fill_rate(self) -> float:
        return self.qty_delivered / self.qty_ordered if self.qty_ordered else 1.0


@dataclass(frozen=True)
class Snapshot:
    """One store x SKU observation at an hour index (0 = start of window)."""

    hour: int
    store_id: str
    sku_id: str
    units_on_hand: int
    units_sold: int

    @property
    def in_stock(self) -> bool:
        return self.units_on_hand > 0


@dataclass(frozen=True)
class Campaign:
    campaign_id: str
    sku_id: str
    city: str
    daily_budget: float
    active: bool


@dataclass(frozen=True)
class Dataset:
    stores: tuple[Store, ...]
    skus: tuple[Sku, ...]
    listings: tuple[Listing, ...]
    purchase_orders: tuple[PurchaseOrder, ...]
    snapshots: tuple[Snapshot, ...]
    campaigns: tuple[Campaign, ...]
    hours: int
    data_age_hours: float = 0.0
    freshness_source: str = "not measured"


@dataclass(frozen=True)
class StockoutFinding:
    sku_id: str
    city: str
    osa: float
    lost_sales_inr: float
    cause: Cause
    evidence: dict
    lost_units: float = 0.0


@dataclass(frozen=True)
class ProposedAction:
    action: str  # "pause_city" | "resume_city"
    campaign_id: str
    sku_id: str
    city: str
    tier: Tier
    spend_at_risk_inr: float
    reason: str
    daily_budget: float = 0.0

"""Shelf availability from public storefronts, bought from a data vendor (Apify).

We do not crawl the platforms ourselves: Blinkit, Zepto and Instamart block
automated clients. Each platform is read through a paid Apify actor, which
returns one row per product per delivery location (tagged with its dark
store). This module turns those rows into one common record.

Token: set APIFY_TOKEN in the environment. It is sent as a bearer header and
never written to disk or logs.
"""

from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

API = "https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
TIMEOUT_S = 600


@dataclass(frozen=True)
class Actor:
    actor_id: str          # Apify "user~name"
    usd_per_row: float     # FREE-tier price per product row (Dec 2026)
    usd_per_start: float


ACTORS: dict[str, Actor] = {
    "blinkit": Actor("memo23~blinkit-scraper", 0.003, 0.005),
    "zepto": Actor("memo23~zepto-product-scraper", 0.0012, 0.0005),
    "instamart": Actor("memo23~swiggy-instamart-scraper", 0.003, 0.005),
}


@dataclass(frozen=True)
class ScanConfig:
    brand: str
    queries: tuple[str, ...]
    locations: tuple[str, ...]
    platforms: tuple[str, ...] = tuple(ACTORS)
    max_items_per_platform: int = 300

    def __post_init__(self) -> None:
        if not self.brand.strip():
            raise ValueError("brand is required")
        if not self.queries or not self.locations:
            raise ValueError("need at least one query and one location")
        unknown = set(self.platforms) - set(ACTORS)
        if unknown:
            raise ValueError(f"unknown platforms: {sorted(unknown)}")
        if self.max_items_per_platform < 1:
            raise ValueError("max_items_per_platform must be >= 1")


@dataclass(frozen=True)
class Observation:
    platform: str
    location: str
    store_id: str
    product_id: str
    name: str
    brand: str
    pack: str
    price: float | None
    mrp: float | None
    in_stock: bool
    sponsored: bool
    search_rank: int | None
    observed_at: str
    url: str


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


def _matches(row: dict, brand: str) -> bool:
    b = brand.lower()
    return b in str(row.get("brand") or "").lower() or b in str(row.get("name") or "").lower()


def _blinkit(r: dict) -> Observation | None:
    if r.get("serviceable") is False:
        return None
    return Observation("blinkit", r.get("location", ""), str(r.get("merchantId", "")),
                       str(r.get("productId", "")), r.get("name", ""), r.get("brand") or "",
                       r.get("unit") or "", _num(r.get("price")), _num(r.get("mrp")),
                       bool(r.get("inStock")), False, None, r.get("scrapedAt", ""),
                       r.get("productUrl") or "")


def _zepto(r: dict) -> Observation:
    price = _num(r.get("discountedPrice")) or _num(r.get("sellingPrice"))
    return Observation("zepto", r.get("location", ""), str(r.get("storeId", "")),
                       str(r.get("variantId") or r.get("productId", "")), r.get("name", ""),
                       r.get("brand") or "", r.get("packSize") or "", price, _num(r.get("mrp")),
                       bool(r.get("inStock")), False, None, r.get("scrapedAt", ""),
                       r.get("productUrl") or "")


def _instamart(r: dict) -> Observation:
    rank = r.get("searchRank")
    return Observation("instamart", r.get("location", ""), str(r.get("storeId", "")),
                       str(r.get("variantId") or r.get("skuId") or r.get("productId", "")),
                       r.get("name", ""), r.get("brand") or "", r.get("packSize") or "",
                       _num(r.get("sellingPrice")), _num(r.get("mrp")), bool(r.get("inStock")),
                       bool(r.get("isSponsored")), rank if isinstance(rank, int) else None,
                       r.get("scrapedAt", ""), r.get("productUrl") or "")


_NORMALIZERS: dict[str, Callable[[dict], Observation | None]] = {
    "blinkit": _blinkit, "zepto": _zepto, "instamart": _instamart}


def normalize(platform: str, raw_rows: list[dict], brand: str) -> tuple[Observation, ...]:
    if platform not in _NORMALIZERS:
        raise ValueError(f"unknown platform: {platform}")
    fn = _NORMALIZERS[platform]
    out = (fn(r) for r in raw_rows if r.get("rowType", "product") == "product" and _matches(r, brand))
    return tuple(o for o in out if o is not None)


def actor_input(platform: str, cfg: ScanConfig) -> dict:
    base = {"searchQueries": list(cfg.queries), "locations": list(cfg.locations),
            "maxItems": cfg.max_items_per_platform}
    if platform == "blinkit":
        return {**base, "brand": cfg.brand, "productsLimit": 100}
    if platform == "zepto":
        return {**base, "brands": [cfg.brand], "maxConcurrency": 3}
    return {**base, "maxItemsPerQuery": cfg.max_items_per_platform}  # no brand filter upstream


def estimate_cost_usd(cfg: ScanConfig) -> float:
    """Worst case: every platform returns its full row cap."""
    return round(sum(ACTORS[p].usd_per_row * cfg.max_items_per_platform + ACTORS[p].usd_per_start
                     for p in cfg.platforms), 4)


def _http_post(url: str, payload: dict, token: str) -> list[dict]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 (fixed https host)
        return json.loads(resp.read())


@dataclass(frozen=True)
class ApifyClient:
    token: str
    post: Callable[[str, dict, str], list[dict]] = _http_post

    @classmethod
    def from_env(cls) -> "ApifyClient":
        token = os.environ.get("APIFY_TOKEN", "").strip()
        if not token:
            raise RuntimeError("APIFY_TOKEN is not set. Create one at console.apify.com > Settings > API.")
        return cls(token=token)

    def run(self, platform: str, payload: dict) -> list[dict]:
        url = API.format(actor=ACTORS[platform].actor_id)
        result = self.post(url, payload, self.token)
        if not isinstance(result, list):
            raise RuntimeError(f"{platform}: unexpected response from Apify")
        return result


def scan(cfg: ScanConfig, client: ApifyClient, raw_dir: Path) -> tuple[Observation, ...]:
    """Run every platform; one failing platform is recorded and does not stop the rest."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    found: list[Observation] = []
    for platform in cfg.platforms:
        try:
            raw = client.run(platform, actor_input(platform, cfg))
        except Exception as exc:  # network, HTTP or actor error: keep the other platforms
            (raw_dir / f"{platform}.error.txt").write_text(f"{type(exc).__name__}: {exc}\n")
            continue
        (raw_dir / f"{platform}.json").write_text(json.dumps(raw, indent=1))
        found.extend(normalize(platform, raw, cfg.brand))
    return tuple(found)

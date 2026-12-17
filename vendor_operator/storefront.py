"""Shelf availability from public storefronts, bought from a data vendor (Apify).

We do not crawl the platforms ourselves: Blinkit, Zepto and Instamart block
automated clients. Each platform is read through a paid Apify actor, which
returns one row per product per delivery location (tagged with its dark
store). This module turns those rows into one common record.

Zepto search only returns in-stock products, so Zepto gets a second pass: every
product found anywhere is looked up by URL at every location, which returns
out-of-stock rows too. Zepto also reports live units left per dark store.

Token: set APIFY_TOKEN in the environment. It is sent as a bearer header and
never written to disk or logs.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

BASE = "https://api.apify.com/v2"
TIMEOUT_S = 60
TERMINAL_BAD = {"FAILED", "ABORTED", "TIMED-OUT", "TIMING-OUT", "ABORTING"}


@dataclass(frozen=True)
class Actor:
    actor_id: str          # Apify "user~name"
    usd_per_row: float     # FREE-tier price per product row (Dec 2026)
    usd_per_start: float


ACTORS: dict[str, Actor] = {
    # memo23~blinkit-scraper was blocked by Blinkit (HTTP 403 on every search, 2026-12-17)
    "blinkit": Actor("krazee_kaushik~blinkit-product-results-scraper", 0.004, 0.00005),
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
    units_left: int | None = None


def short_location(label: str) -> str:
    """Vendors return full geocoded addresses; keep the first two parts."""
    return ", ".join(part.strip() for part in label.split(",")[:2])


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) else None


def _matches(row: dict, brand: str) -> bool:
    b = brand.lower()
    return b in str(row.get("brand") or "").lower() or b in str(row.get("name") or "").lower()


def _blinkit(r: dict) -> Observation:
    units = r.get("inventory")
    return Observation("blinkit", r.get("location", ""), str(r.get("merchant_id", "")),
                       str(r.get("product_id", "")), r.get("name", ""), r.get("brand") or "",
                       r.get("variant") or "", _num(r.get("price")), _num(r.get("mrp")),
                       not r.get("out_of_stock", False), False, None, r.get("timestamp", ""),
                       r.get("product_url") or "", units if isinstance(units, int) else None)


def _zepto(r: dict) -> Observation:
    price = _num(r.get("discountedPrice")) or _num(r.get("sellingPrice"))
    units = r.get("availableQuantity")
    return Observation("zepto", r.get("location", ""), str(r.get("storeId", "")),
                       str(r.get("variantId") or r.get("productId", "")), r.get("name", ""),
                       r.get("brand") or "", r.get("packSize") or "", price, _num(r.get("mrp")),
                       bool(r.get("inStock")), False, None, r.get("scrapedAt", ""),
                       r.get("productUrl") or "", units if isinstance(units, int) else None)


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


def _branded(cfg: ScanConfig) -> list[str]:
    """Platforms without an upstream brand filter search "<brand> <query>" to avoid paying for rival rows."""
    return [q if cfg.brand.lower() in q.lower() else f"{cfg.brand} {q}" for q in cfg.queries]


def actor_input(platform: str, cfg: ScanConfig) -> dict:
    locations = list(cfg.locations)
    if platform == "blinkit":
        per = max(5, cfg.max_items_per_platform // (len(locations) * len(cfg.queries)))
        return {"searchQueries": _branded(cfg), "locations": locations, "productsLimit": per}
    if platform == "zepto":
        return {"searchQueries": list(cfg.queries), "locations": locations,
                "maxItems": cfg.max_items_per_platform, "brands": [cfg.brand], "maxConcurrency": 3}
    return {"searchQueries": _branded(cfg), "locations": locations,
            "maxItems": cfg.max_items_per_platform, "maxItemsPerQuery": cfg.max_items_per_platform}


def zepto_product_pass(found: tuple[Observation, ...], cfg: ScanConfig) -> dict:
    urls = sorted({o.url for o in found if o.platform == "zepto" and o.url})
    return {"searchQueries": [], "startUrls": [{"url": u} for u in urls],
            "locations": list(cfg.locations), "maxItems": cfg.max_items_per_platform,
            "brands": [cfg.brand], "maxConcurrency": 3}


def estimate_cost_usd(cfg: ScanConfig) -> float:
    """Worst case: every run returns its full row cap (Zepto runs twice)."""
    def one(p: str) -> float:
        return ACTORS[p].usd_per_row * cfg.max_items_per_platform + ACTORS[p].usd_per_start
    return round(sum(one(p) for p in cfg.platforms) + (one("zepto") if "zepto" in cfg.platforms else 0), 6)


def _http(method: str, url: str, payload: dict | None, token: str):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 (fixed https host)
        return json.loads(resp.read())


@dataclass(frozen=True)
class ApifyClient:
    """Start a run, poll until it finishes, then read its dataset."""

    token: str
    http: Callable = _http
    poll_s: float = 15.0
    max_polls: int = 160  # 40 minutes at 15 s

    @classmethod
    def from_env(cls) -> "ApifyClient":
        token = os.environ.get("APIFY_TOKEN", "").strip()
        if not token:
            raise RuntimeError("APIFY_TOKEN is not set. Create one at console.apify.com > Settings > API.")
        return cls(token=token)

    def run(self, platform: str, payload: dict) -> list[dict]:
        started = self.http("POST", f"{BASE}/acts/{ACTORS[platform].actor_id}/runs", payload, self.token)["data"]
        run_id, dataset = started["id"], started["defaultDatasetId"]
        for _ in range(self.max_polls):
            status = self.http("GET", f"{BASE}/actor-runs/{run_id}", None, self.token)["data"]["status"]
            if status == "SUCCEEDED":
                items = self.http("GET", f"{BASE}/datasets/{dataset}/items?clean=true&format=json",
                                  None, self.token)
                if not isinstance(items, list):
                    raise RuntimeError(f"{platform}: unexpected dataset response")
                return items
            if status in TERMINAL_BAD:
                raise RuntimeError(f"{platform}: run {run_id} ended {status}")
            time.sleep(self.poll_s)
        raise RuntimeError(f"{platform}: run {run_id} still running after {self.max_polls} polls")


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
        obs = normalize(platform, raw, cfg.brand)
        if platform == "zepto" and obs:
            obs = _zepto_second_pass(obs, cfg, client, raw_dir)
        found.extend(obs)
    return tuple(found)


def _zepto_second_pass(search_obs: tuple[Observation, ...], cfg: ScanConfig,
                       client: ApifyClient, raw_dir: Path) -> tuple[Observation, ...]:
    """Product-URL lookups return out-of-stock rows that search hides. Fall back to search on error."""
    try:
        raw = client.run("zepto", zepto_product_pass(search_obs, cfg))
    except Exception as exc:
        (raw_dir / "zepto_products.error.txt").write_text(f"{type(exc).__name__}: {exc}\n")
        return search_obs
    (raw_dir / "zepto_products.json").write_text(json.dumps(raw, indent=1))
    by_url = normalize("zepto", raw, cfg.brand)
    return by_url or search_obs

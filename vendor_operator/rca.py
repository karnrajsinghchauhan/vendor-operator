"""W1: stockout detection and root cause.

Lost sales use a trailing baseline: each store's in-stock sell-through in the
`window` periods before the stockout began, skipping the period just before
onset. If there is no clean history before onset, any in-stock period is used.

Decision tree, in order (each step needs only brand-authorised data):
  (a) listing inactive in the city            -> LISTING_ISSUE (catalogue ticket)
  (b) city PO fill rate below threshold       -> PO_SHORT_SUPPLY (supply team, W6)
  (c) in-stock sales velocity >= spike ratio  -> DEMAND_SPIKE (forecast update, W6)
  (d) otherwise                               -> DARK_STORE_DEPLETION (KAM note, W2)
"""

from __future__ import annotations

from .metrics import CityView, available, in_stock_rate, index, osa, store_baselines
from .models import Cause, Dataset, StockoutFinding

FILL_RATE_THRESHOLD = 0.8
SPIKE_RATIO = 2.0
BASELINE_GUARD = 1  # periods right before onset, excluded from the baseline


def _baselines(view: CityView, onset: int, lookback: int, end: int) -> dict[str, float]:
    base_end = onset - BASELINE_GUARD
    base = store_baselines(view, max(0, base_end - lookback), base_end) if base_end >= 1 else {}
    return base or store_baselines(view, 0, end)


def _lost_units(view: CityView, start: int, end: int, base: dict[str, float]) -> float:
    fallback = sum(base.values()) / len(base) if base else 0.0
    return sum(base.get(r.store_id, fallback) for r in view.rows
               if start <= r.hour < end and not available(view, r))


def _onset(view: CityView, fallback: int) -> int:
    """First hour any store in the city became unavailable."""
    return min((r.hour for r in view.rows if not available(view, r)), default=fallback)


def _classify(view: CityView, end: int, fill_threshold: float, spike_ratio: float,
              pre_onset: int) -> tuple[Cause, dict]:
    # Compare velocity just before the stockout began with everything earlier,
    # so a spike is not diluted by fixed windows that straddle its start.
    onset = _onset(view, end)
    pre_start = max(1, onset - pre_onset)
    base_rate = in_stock_rate(view, 0, pre_start)
    pre_rate = in_stock_rate(view, pre_start, onset)
    ratio = (pre_rate / base_rate) if (pre_rate is not None and base_rate) else 1.0
    evidence = {"fill_rate": round(view.fill_rate, 3), "velocity_ratio": round(ratio, 2),
                "listing_active": view.listing_active}
    if not view.listing_active:
        return Cause.LISTING_ISSUE, evidence
    if view.fill_rate < fill_threshold:
        return Cause.PO_SHORT_SUPPLY, evidence
    if ratio >= spike_ratio:
        return Cause.DEMAND_SPIKE, evidence
    return Cause.DARK_STORE_DEPLETION, evidence


def detect(ds: Dataset, osa_threshold: float, window_hours: int,
           fill_threshold: float = FILL_RATE_THRESHOLD, spike_ratio: float = SPIKE_RATIO,
           pre_onset: int | None = None) -> tuple[StockoutFinding, ...]:
    """window_hours/pre_onset are in periods: hours for hourly data, days for daily exports."""
    pre_onset = pre_onset if pre_onset is not None else max(1, window_hours // 2)
    end = ds.hours
    start = max(0, end - window_hours)
    findings = []
    for (sku, city), view in index(ds).items():
        window_osa = osa(view, start, end)
        now_osa = osa(view, end - 1, end)  # intraday OSA_DROP trigger
        if window_osa >= osa_threshold and now_osa >= osa_threshold:
            continue
        cause, evidence = _classify(view, end, fill_threshold, spike_ratio, pre_onset)
        oos_stores = {r.store_id for r in view.rows
                      if r.hour == end - 1 and not available(view, r)}
        evidence = {**evidence, "oos_store_share": round(len(oos_stores) / view.store_count, 3)}
        base = _baselines(view, _onset(view, end), max(1, window_hours), end)
        units = _lost_units(view, start, end, base)
        findings.append(StockoutFinding(sku, city, round(window_osa, 3), round(units * view.price, 2),
                                        cause, evidence, lost_units=round(units, 2)))
    return tuple(sorted(findings, key=lambda f: f.lost_sales_inr, reverse=True))

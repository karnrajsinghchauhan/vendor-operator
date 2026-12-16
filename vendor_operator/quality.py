"""W0: data-quality gate. Any failure blocks automated actions downstream."""

from __future__ import annotations

from dataclasses import dataclass

from .models import Dataset


@dataclass(frozen=True)
class QualityReport:
    ok: bool
    issues: tuple[str, ...]


def check(ds: Dataset, max_age_hours: float) -> QualityReport:
    issues: list[str] = []
    if ds.data_age_hours > max_age_hours:
        issues.append(f"stale: data is {ds.data_age_hours}h old (limit {max_age_hours}h)")

    store_ids = {s.store_id for s in ds.stores}
    sku_ids = {k.sku_id for k in ds.skus}
    keys = [(s.hour, s.store_id, s.sku_id) for s in ds.snapshots]
    present = set(keys)

    duplicates = len(keys) - len(present)
    if duplicates:
        issues.append(f"duplicate: {duplicates} repeated store x SKU x hour rows")

    unknown = sum(1 for _, st, sk in present if st not in store_ids or sk not in sku_ids)
    if unknown:
        issues.append(f"unknown: {unknown} rows reference unknown stores or SKUs")

    expected = len(store_ids) * len(sku_ids) * ds.hours
    covered = sum(1 for h, st, sk in present
                  if st in store_ids and sk in sku_ids and 0 <= h < ds.hours)
    if covered < expected:
        issues.append(f"missing: {expected - covered} of {expected} expected rows absent")

    negative = sum(1 for s in ds.snapshots if s.units_on_hand < 0 or s.units_sold < 0)
    if negative:
        issues.append(f"negative: {negative} rows with negative stock or sales")

    return QualityReport(ok=not issues, issues=tuple(issues))

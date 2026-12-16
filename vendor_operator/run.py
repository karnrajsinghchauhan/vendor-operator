"""End-to-end run: W0 quality gate -> W1 root cause -> W2 ad guard -> ledger.

Usage: python -m vendor_operator.run --cities 4 --stores 6 --skus 8 --hours 72
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict

from .adguard import Policy, plan
from .ledger import Ledger
from .quality import check
from .rca import detect
from .simulate import generate


def run(cities: int, stores: int, skus: int, hours: int, seed: int) -> dict:
    t0 = time.perf_counter()
    ds, truth = generate(cities, stores, skus, hours, seed)
    t1 = time.perf_counter()
    report = check(ds, max_age_hours=6)
    findings = detect(ds, osa_threshold=0.8, window_hours=24)
    actions = plan(ds, Policy(0.8, 0.9, 2.0, 5000.0), quality_ok=report.ok)
    ledger = Ledger()
    for a in actions:
        ledger = ledger.append({**asdict(a), "tier": a.tier.name, "dry_run": True})
    t2 = time.perf_counter()

    predicted = {(f.sku_id, f.city): f.cause for f in findings}
    correct = sum(predicted.get(k) == v for k, v in truth.items())
    return {
        "universe": {"cities": cities, "stores": cities * stores, "skus": skus, "hours": hours,
                     "rows": len(ds.snapshots)},
        "quality_ok": report.ok,
        "stockouts_found": len(findings),
        "planted": len(truth),
        "rca_accuracy": round(correct / len(truth), 3),
        "false_alarms": len(set(predicted) - set(truth)),
        "lost_sales_inr_24h": round(sum(f.lost_sales_inr for f in findings), 2),
        "pauses": sum(a.action == "pause_city" for a in actions),
        "ad_spend_protected_inr_per_day": sum(a.spend_at_risk_inr for a in actions
                                              if a.action == "pause_city"),
        "auto_vs_approval": {t: sum(a.tier.name == t for a in actions) for t in ("AUTO", "APPROVAL", "DRAFT_ONLY")},
        "ledger_verified": ledger.verify(),
        "seconds": {"simulate": round(t1 - t0, 2), "workflows": round(t2 - t1, 2)},
        "top_findings": [{**asdict(f), "cause": f.cause.value} for f in findings[:4]],
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--cities", type=int, default=4)
    p.add_argument("--stores", type=int, default=6)
    p.add_argument("--skus", type=int, default=8)
    p.add_argument("--hours", type=int, default=72)
    p.add_argument("--seed", type=int, default=3)
    args = p.parse_args()
    print(json.dumps(run(args.cities, args.stores, args.skus, args.hours, args.seed), indent=2))


if __name__ == "__main__":
    main()

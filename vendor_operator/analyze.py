"""Run W0 -> W1 -> W2 (dry run) -> ledger on a folder of brand exports.

Usage:
  python -m vendor_operator.analyze EXPORT_DIR [--mapping mapping.json]
      [--labels labels.csv] [--window 24] [--max-age 6]

--window is in the export's own periods (24 for hourly data, e.g. 3 for daily).
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from .adguard import Policy, plan
from .calibrate import calibrate, load_labels
from .ingest import load_csv
from .ledger import Ledger
from .quality import check
from .rca import detect

DEFAULT_POLICY = Policy(pause_osa=0.8, resume_osa=0.9, resume_cover_days=2.0, auto_budget_cap=5000.0)


def analyze(folder: str | Path, window: int, mapping_path: str | Path | None = None,
            labels_path: str | Path | None = None, max_age_hours: float = 6.0) -> dict:
    mapping = json.loads(Path(mapping_path).read_text()) if mapping_path else None
    ds = load_csv(folder, mapping)
    quality = check(ds, max_age_hours=max_age_hours)

    calibration = None
    fill, spike = None, None
    if labels_path:
        cal = calibrate(ds, load_labels(labels_path), window=window)
        fill, spike = cal.fill_threshold, cal.spike_ratio
        calibration = {**asdict(cal), "confusion": [
            {"true": t, "predicted": p, "count": n} for (t, p), n in sorted(cal.confusion.items())]}

    kwargs = {k: v for k, v in (("fill_threshold", fill), ("spike_ratio", spike)) if v is not None}
    findings = detect(ds, osa_threshold=0.8, window_hours=window, **kwargs)
    actions = plan(ds, DEFAULT_POLICY, quality_ok=quality.ok)
    records = [{**asdict(a), "tier": a.tier.name, "dry_run": True} for a in actions]
    ledger = Ledger()
    for r in records:
        ledger = ledger.append(r)

    return {
        "periods": ds.hours,
        "quality": {"ok": quality.ok, "issues": list(quality.issues)},
        "stockouts": [{**asdict(f), "cause": f.cause.value} for f in findings],
        "calibration": calibration,
        "actions": [{**r, "rollback_token": e.rollback_token} for r, e in zip(records, ledger.entries)],
        "ledger_verified": ledger.verify(),
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder")
    p.add_argument("--mapping")
    p.add_argument("--labels")
    p.add_argument("--window", type=int, default=24)
    p.add_argument("--max-age", type=float, default=6.0)
    args = p.parse_args()
    result = analyze(args.folder, args.window, args.mapping, args.labels, args.max_age)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()

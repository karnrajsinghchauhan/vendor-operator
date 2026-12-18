"""Run W0 -> W1 -> W2 (dry run) -> ledger on a folder of brand exports.

Usage:
  python -m vendor_operator.analyze EXPORT_DIR [--mapping mapping.json]
      [--labels labels.csv] [--window 24] [--max-age 6]
      [--periods-per-day 24] [--brand NAME] [--report statement.md]
      [--guarantee 200000] [--ledger ledger.jsonl]

--ledger appends this run to a persistent hash-chained ledger: a header that
seals the input-file hashes, code version and parameters, then every finding,
action and the statement total.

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
from .journal import input_manifest, seal_run
from .ledger import Ledger
from .quality import check
from .recovery import DEFAULT_GUARANTEE_INR, build, ledger_payloads, render_markdown
from .rca import detect

DEFAULT_POLICY = Policy(pause_osa=0.8, resume_osa=0.9, resume_cover_days=2.0, auto_budget_cap=5000.0)


def analyze(folder: str | Path, window: int, mapping_path: str | Path | None = None,
            labels_path: str | Path | None = None, max_age_hours: float = 6.0,
            periods_per_day: float = 24.0, guarantee_inr: float = DEFAULT_GUARANTEE_INR,
            ledger_path: str | Path | None = None) -> dict:
    return _analyze(folder, window, mapping_path, labels_path, max_age_hours,
                    periods_per_day, guarantee_inr, ledger_path)[0]


def _journal(ledger_path, folder, mapping_path, labels_path, params, statement, records) -> dict:
    extra = [p for p in (mapping_path, labels_path) if p]
    payloads = (ledger_payloads(statement.items, statement.ad_spend_at_risk_inr_per_day)
                + [{"kind": "action", **r} for r in records]
                + [{"kind": "statement_total", "total_found_inr": statement.total_found_inr,
                    "window_days": statement.window_days, "proof_hash": statement.proof_hash}])
    seal = seal_run(ledger_path, input_manifest(folder, extra=extra), payloads, params=params)
    return asdict(seal)


def _analyze(folder, window, mapping_path, labels_path, max_age_hours, periods_per_day,
             guarantee_inr, ledger_path=None):
    if periods_per_day <= 0:
        raise ValueError("periods_per_day must be positive")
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

    statement = build(ds, findings, actions, window_days=window / periods_per_day,
                      guarantee_inr=guarantee_inr)
    recovery = {**asdict(statement), "items": [{**asdict(i), "cause": i.cause.value}
                                               for i in statement.items]}
    params = {"window": window, "max_age_hours": max_age_hours,
              "periods_per_day": periods_per_day, "guarantee_inr": guarantee_inr}
    run_seal = (_journal(ledger_path, folder, mapping_path, labels_path, params, statement, records)
                if ledger_path else None)

    return {
        "recovery": recovery,
        "periods": ds.hours,
        "quality": {"ok": quality.ok, "issues": list(quality.issues)},
        "stockouts": [{**asdict(f), "cause": f.cause.value} for f in findings],
        "calibration": calibration,
        "actions": [{**r, "rollback_token": e.rollback_token} for r, e in zip(records, ledger.entries)],
        "ledger_verified": ledger.verify(),
        "run_seal": run_seal,
    }, statement


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("folder")
    p.add_argument("--mapping")
    p.add_argument("--labels")
    p.add_argument("--window", type=int, default=24)
    p.add_argument("--max-age", type=float, default=6.0)
    p.add_argument("--periods-per-day", type=float, default=24.0)
    p.add_argument("--guarantee", type=float, default=DEFAULT_GUARANTEE_INR)
    p.add_argument("--brand", default="Your brand")
    p.add_argument("--report", help="write the rupees-found statement (markdown) here")
    p.add_argument("--ledger", help="append this run to a persistent ledger (JSONL) here")
    args = p.parse_args()
    result, statement = _analyze(args.folder, args.window, args.mapping, args.labels,
                                 args.max_age, args.periods_per_day, args.guarantee,
                                 args.ledger)
    if args.report:
        Path(args.report).write_text(render_markdown(statement, brand=args.brand))
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()

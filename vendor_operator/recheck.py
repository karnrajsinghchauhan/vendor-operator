"""Measured recovery: re-check last run's stockouts against the next export.

Reads the most recent `analyze` run from the persistent ledger, runs stockout
detection on a newer export, and marks every earlier line as resolved (the
SKU-city is back above the availability bar) or still out. The result is
sealed into the same ledger, chained after the claim it checks.

"Recovered per day" is modelled: the earlier daily loss of each resolved line,
on the assumption that the loss would have continued. It is labelled as such
and is the input to a proper counterfactual later, not a substitute for one.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from .ingest import load_csv
from .journal import JournalError, input_manifest, load, seal_run
from .rca import detect


class RecheckError(ValueError):
    pass


@dataclass(frozen=True)
class RecheckItem:
    sku_id: str
    city: str
    prior_cause: str
    prior_owner: str
    prior_lost_sales_inr: float
    status: str  # "resolved" | "still_out"
    now_osa: float
    now_lost_sales_inr: float
    now_cause: str | None


@dataclass(frozen=True)
class RecheckResult:
    against_seq: int
    against_sealed_at: str
    items: tuple[RecheckItem, ...]
    resolved: int
    still_out: int
    new_stockouts: int
    modelled_recovered_inr_per_day: float
    still_losing_inr: float
    window_days: float
    run_seal: dict | None = None


def _runs(ledger_path: str | Path) -> list[tuple[int, dict, list[dict]]]:
    runs: list[tuple[int, dict, list[dict]]] = []
    for e in load(ledger_path).entries:
        body = json.loads(e.payload)
        if body.get("kind") == "run_header":
            runs.append((e.seq, body, []))
        elif runs:
            runs[-1][2].append(body)
    return runs


def last_analyze_run(ledger_path: str | Path) -> tuple[int, dict, list[dict]]:
    led = load(ledger_path)
    if not led.entries:
        raise RecheckError(f"{Path(ledger_path).name}: ledger is empty; run analyze --ledger first")
    if not led.verify():
        raise RecheckError(f"{Path(ledger_path).name}: chain does not verify; refusing to recheck")
    for seq, header, body in reversed(_runs(ledger_path)):
        if header.get("params", {}).get("mode", "analyze") == "analyze":
            return seq, header, body
    raise RecheckError("no analyze run found in the ledger")


def recheck(ledger_path: str | Path, folder: str | Path, window: int | None = None,
            mapping_path: str | Path | None = None, osa_threshold: float = 0.8,
            seal: bool = True) -> RecheckResult:
    seq, header, body = last_analyze_run(ledger_path)
    params = header.get("params", {})
    window = window or int(params.get("window", 24))
    manifest = input_manifest(folder, extra=[mapping_path] if mapping_path else [])
    if manifest == header.get("inputs"):
        raise RecheckError("this is the same export the claim was made on; recheck needs a newer one")

    mapping = json.loads(Path(mapping_path).read_text()) if mapping_path else None
    now = {(f.sku_id, f.city): f for f in detect(load_csv(folder, mapping), osa_threshold, window)}
    prior = [b for b in body if b.get("kind") == "stockout"]
    total = next((b for b in body if b.get("kind") == "statement_total"), {})
    window_days = float(total.get("window_days") or 1.0)

    items = tuple(_item(p, now.get((p["sku"], p["city"]))) for p in prior)
    resolved = [i for i in items if i.status == "resolved"]
    result = RecheckResult(
        against_seq=seq, against_sealed_at=str(header.get("sealed_at")), items=items,
        resolved=len(resolved), still_out=len(items) - len(resolved),
        new_stockouts=len(set(now) - {(p["sku"], p["city"]) for p in prior}),
        modelled_recovered_inr_per_day=round(sum(i.prior_lost_sales_inr for i in resolved) / window_days, 2),
        still_losing_inr=round(sum(i.now_lost_sales_inr for i in items), 2),
        window_days=window_days)
    if not seal:
        return result
    run_seal = seal_run(ledger_path, manifest, _payloads(result),
                        params={"mode": "recheck", "against_seq": seq, "window": window})
    return RecheckResult(**{**asdict(result), "items": items, "run_seal": asdict(run_seal)})


def _item(prior: dict, finding) -> RecheckItem:
    return RecheckItem(
        sku_id=prior["sku"], city=prior["city"], prior_cause=prior["cause"],
        prior_owner=prior.get("owner", ""), prior_lost_sales_inr=float(prior["lost_sales_inr"]),
        status="still_out" if finding else "resolved",
        now_osa=finding.osa if finding else 1.0,
        now_lost_sales_inr=finding.lost_sales_inr if finding else 0.0,
        now_cause=finding.cause.value if finding else None)


def _payloads(r: RecheckResult) -> list[dict]:
    lines = [{"kind": "recheck_item", **asdict(i)} for i in r.items]
    return lines + [{"kind": "recheck_total", "against_seq": r.against_seq, "resolved": r.resolved,
                     "still_out": r.still_out, "new_stockouts": r.new_stockouts,
                     "modelled_recovered_inr_per_day": r.modelled_recovered_inr_per_day,
                     "still_losing_inr": r.still_losing_inr}]


def render_markdown(r: RecheckResult, brand: str) -> str:
    lines = [f"# {brand}: recovery check", "",
             f"Checked against the claim sealed at {r.against_sealed_at} (ledger entry {r.against_seq}).", "",
             f"**{r.resolved} of {len(r.items)} stockouts resolved.** Modelled recovery: "
             f"₹{r.modelled_recovered_inr_per_day:,.0f} a day of lost sales no longer running. "
             f"Still losing ₹{r.still_losing_inr:,.0f} in this window on lines not yet fixed. "
             f"{r.new_stockouts} new stockouts appeared (run analyze to route them).", "",
             "| SKU | City | Owner | Was losing | Status | Now losing |", "|---|---|---|---:|---|---:|"]
    for i in r.items:
        status = "resolved" if i.status == "resolved" else f"still out ({i.now_osa:.0%} available)"
        lines.append(f"| {i.sku_id} | {i.city} | {i.prior_owner} | ₹{i.prior_lost_sales_inr:,.0f} | "
                     f"{status} | ₹{i.now_lost_sales_inr:,.0f} |")
    lines += ["", "## Method", "",
              "- Resolved: the SKU-city is back above the availability bar in the new export.",
              "- Modelled recovery assumes each resolved loss would otherwise have continued at its "
              "earlier daily rate. It is not a controlled measurement; a holdout or "
              "difference-in-differences comparison is needed for a hard claim.", ""]
    if r.run_seal:
        lines += [f"Sealed in the ledger after the claim it checks. Last hash: `{r.run_seal['last_hash']}`.", ""]
    return "\n".join(lines)


__all__ = ["RecheckError", "RecheckItem", "RecheckResult", "JournalError", "last_analyze_run",
           "recheck", "render_markdown"]

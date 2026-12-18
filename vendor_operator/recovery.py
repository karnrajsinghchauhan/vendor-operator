"""The USP: a rupees-found statement, sealed in the ledger.

Every stockout becomes one line with a rupee figure, a named owner and a next
step. Ad spend still running into out-of-stock cities is counted alongside.
Every line is appended to the hash-chained ledger, so the statement carries a
proof hash the brand can re-verify. "Found" is not "recovered": recovery is
measured only after the owner acts, by re-running on the next export.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .ledger import Ledger
from .models import Cause, Dataset, ProposedAction, StockoutFinding

DEFAULT_GUARANTEE_INR = 200_000.0


@dataclass(frozen=True)
class Route:
    owner: str
    next_step: str


ROUTES: dict[Cause, Route] = {
    Cause.LISTING_ISSUE: Route(
        "Catalogue / KAM",
        "Raise a listing ticket with the platform KAM; stock is on hand but the listing is off."),
    Cause.PO_SHORT_SUPPLY: Route(
        "Supply / distributor",
        "Short-filled PO: fix dispatch, check for fill-rate debit notes, re-plan the next PO."),
    Cause.DEMAND_SPIKE: Route(
        "Demand planning",
        "Demand jumped: raise the forecast and the next PO for this city."),
    Cause.DARK_STORE_DEPLETION: Route(
        "Platform KAM",
        "Some dark stores ran dry while the city had stock: ask for a transfer or replenishment."),
}


@dataclass(frozen=True)
class RecoveryItem:
    sku_id: str
    city: str
    cause: Cause
    owner: str
    next_step: str
    osa: float
    lost_sales_inr: float
    po_fill_rate: float
    po_shortfall_units: int
    evidence: dict


@dataclass(frozen=True)
class Statement:
    items: tuple[RecoveryItem, ...]
    by_cause: dict[str, float]
    lost_sales_inr: float
    ad_spend_at_risk_inr_per_day: float
    window_days: float
    total_found_inr: float
    guarantee_inr: float
    guarantee_met: bool
    proof_hash: str
    ledger_verified: bool


def _po_totals(ds: Dataset) -> dict[tuple[str, str], tuple[int, int]]:
    totals: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for po in ds.purchase_orders:
        totals[(po.sku_id, po.city)][0] += po.qty_ordered
        totals[(po.sku_id, po.city)][1] += po.qty_delivered
    return {k: (o, d) for k, (o, d) in totals.items()}


def _item(f: StockoutFinding, po: tuple[int, int] | None) -> RecoveryItem:
    ordered, delivered = po or (0, 0)
    fill = delivered / ordered if ordered else 1.0
    shortfall = max(0, ordered - delivered) if f.cause == Cause.PO_SHORT_SUPPLY else 0
    route = ROUTES[f.cause]
    return RecoveryItem(f.sku_id, f.city, f.cause, route.owner, route.next_step, f.osa,
                        f.lost_sales_inr, round(fill, 3), shortfall, dict(f.evidence))


def ledger_payloads(items: tuple[RecoveryItem, ...], ad_per_day: float) -> list[dict]:
    """The entries that seal a statement, in order. Shared by the proof hash and the journal."""
    lines = [{"kind": "stockout", "sku": it.sku_id, "city": it.city, "cause": it.cause.value,
              "owner": it.owner, "lost_sales_inr": it.lost_sales_inr,
              "po_shortfall_units": it.po_shortfall_units} for it in items]
    return lines + [{"kind": "ad_spend_at_risk", "inr_per_day": ad_per_day}]


def _seal(items: tuple[RecoveryItem, ...], ad_per_day: float) -> Ledger:
    ledger = Ledger()
    for payload in ledger_payloads(items, ad_per_day):
        ledger = ledger.append(payload)
    return ledger


def build(ds: Dataset, findings: tuple[StockoutFinding, ...] | list,
          actions: tuple[ProposedAction, ...] | list, window_days: float,
          guarantee_inr: float = DEFAULT_GUARANTEE_INR) -> Statement:
    if window_days <= 0:
        raise ValueError("window_days must be positive")
    if guarantee_inr < 0:
        raise ValueError("guarantee_inr must be non-negative")

    pos = _po_totals(ds)
    items = tuple(_item(f, pos.get((f.sku_id, f.city))) for f in findings)
    by_cause: dict[str, float] = {}
    for it in items:
        by_cause = {**by_cause, it.cause.value: round(by_cause.get(it.cause.value, 0.0) + it.lost_sales_inr, 2)}
    lost = round(sum(it.lost_sales_inr for it in items), 2)
    ad = round(sum(a.spend_at_risk_inr for a in actions if a.action == "pause_city"), 2)
    total = round(lost + ad * window_days, 2)
    ledger = _seal(items, ad)
    return Statement(items, by_cause, lost, ad, window_days, total, guarantee_inr,
                     total >= guarantee_inr, ledger.entries[-1].hash, ledger.verify())


def _inr(x: float) -> str:
    return f"₹{x:,.0f}"


def render_markdown(st: Statement, brand: str) -> str:
    head = [f"# {brand}: rupees found", ""]
    if not st.items:
        return "\n".join(head + ["No stockouts in this window. Nothing to route.", "",
                                 f"Proof hash: `{st.proof_hash}`", ""])
    days = f"{st.window_days:g} day" + ("" if st.window_days == 1 else "s")
    lines = head + [
        f"**{_inr(st.total_found_inr)} found in {days}**: {_inr(st.lost_sales_inr)} of lost sales "
        f"across {len(st.items)} stockouts, plus {_inr(st.ad_spend_at_risk_inr_per_day)} a day "
        "of ad spend still running into out-of-stock cities.",
        "",
        "These are rupees found, not yet recovered. Recovery is measured on the next export, "
        "after each owner below acts.",
        "",
        "## Who has to act",
        "",
        "| SKU | City | Lost sales | Availability | Cause | Owner | Next step |",
        "|---|---|---:|---:|---|---|---|",
    ]
    for it in st.items:
        cause = it.cause.value.replace("_", " ")
        if it.po_shortfall_units:
            cause += f" ({it.po_shortfall_units:,} units short, fill {it.po_fill_rate:.0%})"
        lines.append(f"| {it.sku_id} | {it.city} | {_inr(it.lost_sales_inr)} | {it.osa:.0%} | "
                     f"{cause} | {it.owner} | {it.next_step} |")
    lines += ["", "## Lost sales by cause", "", "| Cause | Lost sales |", "|---|---:|"]
    lines += [f"| {c.replace('_', ' ')} | {_inr(v)} |"
              for c, v in sorted(st.by_cause.items(), key=lambda kv: -kv[1])]
    verdict = "met" if st.guarantee_met else "not met"
    lines += ["", "## Guarantee", "",
              f"Threshold {_inr(st.guarantee_inr)}: **{verdict}** ({_inr(st.total_found_inr)} found).",
              "", "## Proof", "",
              f"Every line above is sealed in a hash-chained ledger. Proof hash: `{st.proof_hash}` "
              f"(ledger verified: {'yes' if st.ledger_verified else 'NO'}). Re-running on the same "
              "export gives the same hash; any edited figure breaks it.", ""]
    return "\n".join(lines)

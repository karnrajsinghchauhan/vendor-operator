"""The USP: a rupees-found statement, sealed in the ledger.

Every stockout becomes one line with a rupee figure, a named owner and a next
step. Lost sales are shown as a value ladder: consumer sales (GMV), then what
the brand would have been paid (trade price), then gross margin, as far as the
brand's inputs allow. Ad budget exposed to out-of-stock stores is a separate,
labelled estimate. Every line is sealed in the hash-chained ledger.

The statement has tiers. This module produces "found, not yet actioned".
"Measured recovered" comes only from `recheck` on the next export.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .ledger import Ledger
from .models import Cause, Dataset, ProposedAction, Sku, StockoutFinding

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
    lost_sales_inr: float  # consumer sales value (GMV)
    po_fill_rate: float
    po_shortfall_units: int
    evidence: dict
    lost_units: float = 0.0
    lost_net_revenue_inr: float | None = None  # at trade price, if known
    lost_gross_margin_inr: float | None = None  # trade price minus unit cost, if both known


@dataclass(frozen=True)
class Statement:
    items: tuple[RecoveryItem, ...]
    by_cause: dict[str, float]
    lost_sales_inr: float
    ad_spend_at_risk_inr_per_day: float  # estimate: budget x share of stores out
    window_days: float
    total_found_inr: float
    guarantee_inr: float
    guarantee_met: bool
    proof_hash: str
    ledger_verified: bool
    lost_net_revenue_inr: float | None = None
    lost_gross_margin_inr: float | None = None
    margin_coverage: str = ""
    notes: tuple[str, ...] = ()


def _po_totals(ds: Dataset) -> dict[tuple[str, str], tuple[int, int]]:
    totals: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for po in ds.purchase_orders:
        totals[(po.sku_id, po.city)][0] += po.qty_ordered
        totals[(po.sku_id, po.city)][1] += po.qty_delivered
    return {k: (o, d) for k, (o, d) in totals.items()}


def _ladder(units: float, sku: Sku | None) -> tuple[float | None, float | None]:
    if sku is None or sku.trade_price is None:
        return None, None
    net = round(units * sku.trade_price, 2)
    if sku.unit_cost is None:
        return net, None
    return net, round(units * (sku.trade_price - sku.unit_cost), 2)


def _item(f: StockoutFinding, po: tuple[int, int] | None, sku: Sku | None) -> RecoveryItem:
    ordered, delivered = po or (0, 0)
    fill = delivered / ordered if ordered else 1.0
    shortfall = max(0, ordered - delivered) if f.cause == Cause.PO_SHORT_SUPPLY else 0
    route = ROUTES[f.cause]
    net, margin = _ladder(f.lost_units, sku)
    return RecoveryItem(f.sku_id, f.city, f.cause, route.owner, route.next_step, f.osa,
                        f.lost_sales_inr, round(fill, 3), shortfall, dict(f.evidence),
                        f.lost_units, net, margin)


def ledger_payloads(items: tuple[RecoveryItem, ...], ad_per_day: float) -> list[dict]:
    """The entries that seal a statement, in order. Shared by the proof hash and the journal."""
    lines = [{"kind": "stockout", "sku": it.sku_id, "city": it.city, "cause": it.cause.value,
              "owner": it.owner, "lost_units": it.lost_units, "lost_sales_inr": it.lost_sales_inr,
              "lost_net_revenue_inr": it.lost_net_revenue_inr,
              "lost_gross_margin_inr": it.lost_gross_margin_inr,
              "po_shortfall_units": it.po_shortfall_units} for it in items]
    return lines + [{"kind": "ad_budget_exposed_estimate", "inr_per_day": ad_per_day}]


def _seal(items: tuple[RecoveryItem, ...], ad_per_day: float) -> Ledger:
    ledger = Ledger()
    for payload in ledger_payloads(items, ad_per_day):
        ledger = ledger.append(payload)
    return ledger


def _partial_sum(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return round(sum(known), 2) if known else None


def _coverage(items: tuple[RecoveryItem, ...]) -> str:
    if not items:
        return ""
    net = sum(it.lost_net_revenue_inr is not None for it in items)
    margin = sum(it.lost_gross_margin_inr is not None for it in items)
    return f"trade price on {net} of {len(items)} lines; unit cost on {margin} of {len(items)}"


def build(ds: Dataset, findings: tuple[StockoutFinding, ...] | list,
          actions: tuple[ProposedAction, ...] | list, window_days: float,
          guarantee_inr: float = DEFAULT_GUARANTEE_INR, notes: tuple[str, ...] = ()) -> Statement:
    if window_days <= 0:
        raise ValueError("window_days must be positive")
    if guarantee_inr < 0:
        raise ValueError("guarantee_inr must be non-negative")

    pos = _po_totals(ds)
    skus = {k.sku_id: k for k in ds.skus}
    items = tuple(_item(f, pos.get((f.sku_id, f.city)), skus.get(f.sku_id)) for f in findings)
    by_cause: dict[str, float] = {}
    for it in items:
        by_cause = {**by_cause, it.cause.value: round(by_cause.get(it.cause.value, 0.0) + it.lost_sales_inr, 2)}
    lost = round(sum(it.lost_sales_inr for it in items), 2)
    ad = round(sum(a.spend_at_risk_inr for a in actions if a.action == "pause_city"), 2)
    total = round(lost + ad * window_days, 2)
    ledger = _seal(items, ad)
    return Statement(items, by_cause, lost, ad, window_days, total, guarantee_inr,
                     total >= guarantee_inr, ledger.entries[-1].hash, ledger.verify(),
                     _partial_sum([it.lost_net_revenue_inr for it in items]),
                     _partial_sum([it.lost_gross_margin_inr for it in items]),
                     _coverage(items), tuple(notes))


def _inr(x: float | None) -> str:
    return "not supplied" if x is None else f"₹{x:,.0f}"


def _ladder_lines(st: Statement) -> list[str]:
    lines = ["## What the lost sales are worth", "",
             "| Measure | Lost in window |", "|---|---:|",
             f"| Consumer sales (GMV, at selling price) | {_inr(st.lost_sales_inr)} |",
             f"| Brand revenue (at trade price, ex-GST) | {_inr(st.lost_net_revenue_inr)} |",
             f"| Gross margin (trade price minus unit cost) | {_inr(st.lost_gross_margin_inr)} |", ""]
    if st.lost_gross_margin_inr is None:
        lines += ["Add `trade_price` and `unit_cost` columns to `skus.csv` to see what this costs "
                  "the brand, not just the platform.", ""]
    else:
        lines += [f"Coverage: {st.margin_coverage}.", ""]
    return lines


def render_markdown(st: Statement, brand: str) -> str:
    head = [f"# {brand}: rupees found", ""]
    if not st.items:
        return "\n".join(head + ["No stockouts in this window. Nothing to route.", "",
                                 f"Proof hash: `{st.proof_hash}`", ""] + _footer(st))
    days = f"{st.window_days:g} day" + ("" if st.window_days == 1 else "s")
    lines = head + [
        f"**{_inr(st.total_found_inr)} found in {days}**: {_inr(st.lost_sales_inr)} of lost sales "
        f"across {len(st.items)} stockouts, plus an estimated {_inr(st.ad_spend_at_risk_inr_per_day)} "
        "a day of ad budget exposed to out-of-stock dark stores.",
        "",
        "| Tier | Status |", "|---|---|",
        "| Found, not yet actioned | Everything on this page |",
        "| Measured recovered | Run `shelfguard recheck` on the next export |",
        "| Verified saved | Needs the brand's ad logs or a credit note; none claimed here |",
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
    lines += [""] + _ladder_lines(st)
    lines += ["## Lost sales by cause", "", "| Cause | Lost sales |", "|---|---:|"]
    lines += [f"| {c.replace('_', ' ')} | {_inr(v)} |"
              for c, v in sorted(st.by_cause.items(), key=lambda kv: -kv[1])]
    verdict = "met" if st.guarantee_met else "not met"
    lines += ["", "## Ad budget exposed (estimate)", "",
              f"{_inr(st.ad_spend_at_risk_inr_per_day)} a day: each paused campaign's daily budget "
              "times the share of the city's dark stores out of stock now. Platforms say they stop "
              "serving ads where stock is gone, so treat this as exposure, not proven waste, until "
              "it is checked against the ad account's own logs.",
              "", "## Guarantee", "",
              f"Threshold {_inr(st.guarantee_inr)}: **{verdict}** ({_inr(st.total_found_inr)} found).",
              "", "## Proof", "",
              f"Every line above is sealed in a hash-chained ledger. Proof hash: `{st.proof_hash}` "
              f"(ledger verified: {'yes' if st.ledger_verified else 'NO'}). Re-running on the same "
              "export gives the same hash; any edited figure breaks it.", ""]
    return "\n".join(lines + _footer(st))


def _footer(st: Statement) -> list[str]:
    method = ["## Method", "",
              "- Lost sales: each store's in-stock sell-through in the window before the stockout "
              "began (skipping the last period before onset), times the periods it was unavailable, "
              "times the selling price.",
              "- Cause: a fixed decision tree (listing, then PO fill rate, then demand velocity, "
              "then dark-store depletion). Evidence for each line is in the JSON output.",
              "- These figures are modelled from the brand's exports. They are not a counterfactual "
              "and carry no confidence interval yet."]
    return method + [f"- {n}" for n in st.notes] + [""]

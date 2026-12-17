"""Availability grid (product x location, per platform), rendered as markdown or HTML.

A cell is "in" (in stock), "low" (in stock, LOW_STOCK units or fewer left),
"out" (listed but out of stock) or absent. An absent cell for a product seen at
other locations is a "gap": not carried there, or out of stock and hidden by the
platform's search. Availability counts listed cells only.
"""

from __future__ import annotations

import csv
import html
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from .storefront import Observation, short_location

LOW_STOCK = 3


@dataclass(frozen=True)
class PlatformGrid:
    products: tuple[str, ...]
    locations: tuple[str, ...]
    cells: dict[tuple[str, str], str]

    @property
    def in_stock(self) -> int:
        return sum(v in ("in", "low") for v in self.cells.values())

    @property
    def low_stock(self) -> int:
        return sum(v == "low" for v in self.cells.values())

    @property
    def gaps(self) -> int:
        return len(self.products) * len(self.locations) - len(self.cells)

    @property
    def out_of_stock(self) -> int:
        return sum(v == "out" for v in self.cells.values())

    @property
    def listed(self) -> int:
        return len(self.cells)

    @property
    def availability(self) -> float:
        return self.in_stock / self.listed if self.listed else 0.0

    def out_by_location(self) -> dict[str, int]:
        return {loc: sum(1 for (_, l), v in self.cells.items() if l == loc and v == "out")
                for loc in self.locations}


@dataclass(frozen=True)
class Grid:
    platforms: dict[str, PlatformGrid]

    @property
    def out_of_stock_total(self) -> int:
        return sum(p.out_of_stock for p in self.platforms.values())

    @property
    def low_stock_total(self) -> int:
        return sum(p.low_stock for p in self.platforms.values())


def _label(o: Observation) -> str:
    return f"{o.name} ({o.pack})" if o.pack else o.name


def build_grid(obs: tuple[Observation, ...]) -> Grid:
    platforms: dict[str, PlatformGrid] = {}
    for platform in sorted({o.platform for o in obs}):
        rows = [o for o in obs if o.platform == platform]
        cells: dict[tuple[str, str], str] = {}
        rank = {"out": 0, "low": 1, "in": 2}
        for o in rows:
            key = (_label(o), short_location(o.location))
            low = o.units_left is not None and o.units_left <= LOW_STOCK
            state = ("low" if low else "in") if o.in_stock else "out"
            # several rows for one cell (two queries): keep the best state seen
            if rank[state] > rank.get(cells.get(key, ""), -1):
                cells = {**cells, key: state}
        platforms = {**platforms, platform: PlatformGrid(
            tuple(sorted({k[0] for k in cells})), tuple(sorted({k[1] for k in cells})), cells)}
    return Grid(platforms)


_SYMBOL = {"in": "✅", "low": "🟠", "out": "❌"}


def render_markdown(grid: Grid, brand: str) -> str:
    lines = [f"# {brand}: shelf availability", ""]
    if not grid.platforms:
        return "\n".join(lines + ["No listings found for this brand in the scanned locations.", ""])
    listed = sum(p.listed for p in grid.platforms.values())
    lines += [f"**{grid.out_of_stock_total} out-of-stock listings** and **{grid.low_stock_total} on low stock** "
              f"({LOW_STOCK} or fewer units left) out of {listed} listed product-location pairs.", "",
              "| Platform | Availability | Out of stock | Low stock | Gaps | Listed |",
              "|---|---:|---:|---:|---:|---:|"]
    lines += [f"| {n} | {p.availability:.0%} | {p.out_of_stock} | {p.low_stock} | {p.gaps} | {p.listed} |"
              for n, p in grid.platforms.items()]
    for name, p in grid.platforms.items():
        lines += ["", f"## {name}", "", "| Product | " + " | ".join(p.locations) + " |",
                  "|---|" + "---|" * len(p.locations)]
        for prod in p.products:
            row = [_SYMBOL.get(p.cells.get((prod, loc), ""), "·") for loc in p.locations]
            lines.append(f"| {prod} | " + " | ".join(row) + " |")
    lines += ["", f"✅ in stock · 🟠 low stock (≤{LOW_STOCK} left) · ❌ out of stock · "
              "`·` gap: not found there (not carried, or out of stock and hidden by search)", "",
              "Source: public storefront data via Apify actors (memo23). One snapshot; "
              "availability changes through the day.", ""]
    return "\n".join(lines)


_CSS = """body{font:14px/1.45 -apple-system,system-ui,sans-serif;margin:32px;color:#1d1d1f}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px;text-transform:capitalize}
.lead{font-size:18px;margin:8px 0 20px}table{border-collapse:collapse;margin-bottom:8px}
th,td{border:1px solid #e3e3e3;padding:6px 10px;text-align:center}th:first-child,td:first-child{text-align:left}
td.in{background:#e3f4e6}td.low{background:#fdecc8}td.out{background:#fbe0de;font-weight:600}td.none{color:#aaa}
.note{color:#666;font-size:12px;margin-top:24px}"""


def render_html(grid: Grid, brand: str) -> str:
    e = html.escape
    body = [f"<h1>{e(brand)}: shelf availability</h1>"]
    if not grid.platforms:
        body.append("<p>No listings found for this brand in the scanned locations.</p>")
    else:
        listed = sum(p.listed for p in grid.platforms.values())
        body.append(f"<p class=lead><b>{grid.out_of_stock_total} out-of-stock listings</b> and "
                    f"<b>{grid.low_stock_total} on low stock</b> (≤{LOW_STOCK} units left) "
                    f"out of {listed} listed product-location pairs.</p>")
        for name, p in grid.platforms.items():
            body.append(f"<h2>{e(name)}: {p.availability:.0%} available</h2><table><tr><th>Product</th>"
                        + "".join(f"<th>{e(l)}</th>" for l in p.locations) + "</tr>")
            for prod in p.products:
                tds = []
                for loc in p.locations:
                    v = p.cells.get((prod, loc))
                    text = {"in": "in stock", "low": "LOW", "out": "OUT"}.get(v, "")
                    tds.append(f"<td class={v}>{text}</td>" if v else "<td class=none>·</td>")
                body.append(f"<tr><td>{e(prod)}</td>{''.join(tds)}</tr>")
            body.append("</table>")
    body.append("<p class=note>Public storefront data via Apify actors (memo23). One snapshot; "
                "availability changes through the day. LOW = 3 or fewer units left at that dark store. · = not found there (not carried, or out of stock and hidden by search).</p>")
    return ("<!DOCTYPE html><html lang=en><head><meta charset=utf-8>"
            f"<title>{e(brand)} shelf availability</title><style>{_CSS}</style></head><body>"
            + "".join(body) + "</body></html>")


def append_history(path: Path, obs: tuple[Observation, ...], run_id: str) -> None:
    cols = ["run_id"] + [f.name for f in fields(Observation)]
    new = not path.exists()
    with path.open("a", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        if new:
            w.writeheader()
        for o in obs:
            w.writerow({"run_id": run_id, **asdict(o)})

import json
from pathlib import Path

from vendor_operator.heatmap import Grid, append_history, build_grid, render_html, render_markdown
from vendor_operator.storefront import normalize

FIX = Path(__file__).parent / "fixtures"


def all_obs():
    out = []
    for p in ("blinkit", "zepto", "instamart"):
        out.extend(normalize(p, json.loads((FIX / f"{p}_rows.json").read_text()), brand="Farmley"))
    return tuple(out)


def test_grid_marks_in_stock_out_of_stock_and_not_listed():
    g = build_grid(all_obs())
    assert isinstance(g, Grid)
    b = g.platforms["blinkit"]
    peri = next(k for k in b.products if "Peri Peri" in k)
    cream = next(k for k in b.products if "Cream" in k)
    assert b.cells[(peri, "Saket, New Delhi")] == "in"
    assert b.cells[(peri, "Rohini, New Delhi")] == "out"
    assert b.cells.get((cream, "Saket, New Delhi"), "absent") == "absent"


def test_availability_counts_only_listed_cells():
    g = build_grid(all_obs())
    b = g.platforms["blinkit"]
    assert (b.in_stock, b.out_of_stock, b.low_stock, b.listed) == (3, 1, 1, 4)
    assert b.availability == 3 / 4
    assert g.out_of_stock_total == 1 + 1 + 1


def test_markdown_leads_with_the_out_of_stock_count():
    md = render_markdown(build_grid(all_obs()), brand="Farmley")
    assert md.startswith("# Farmley: shelf availability")
    assert "3 out-of-stock listings" in md
    assert "Rohini, New Delhi" in md


def test_html_is_self_contained():
    html = render_html(build_grid(all_obs()), brand="Farmley")
    assert html.startswith("<!DOCTYPE html>")
    assert "<script src" not in html and "Farmley" in html


def test_empty_scan_is_honest():
    md = render_markdown(build_grid(()), brand="X")
    assert "no listings found" in md.lower()


def test_history_appends_with_header_once(tmp_path):
    path = tmp_path / "history.csv"
    obs = all_obs()
    append_history(path, obs, run_id="r1")
    append_history(path, obs, run_id="r2")
    lines = path.read_text().splitlines()
    assert lines[0].startswith("run_id,")
    assert len(lines) == 1 + 2 * len(obs)


def test_low_stock_is_its_own_state():
    from dataclasses import replace
    obs = all_obs()
    z = [o for o in obs if o.platform == "zepto" and o.in_stock][0]
    low = replace(z, units_left=2)
    g = build_grid(tuple(o for o in obs if o is not z) + (low,))
    cell = g.platforms["zepto"].cells[(f"{low.name} ({low.pack})", low.location)]
    assert cell == "low"
    assert g.platforms["zepto"].low_stock == 1
    assert "low stock" in render_markdown(g, brand="Farmley").lower()


def test_missing_cells_are_counted_as_gaps():
    g = build_grid(all_obs())
    b = g.platforms["blinkit"]
    assert b.gaps == 2  # Cream & Onion and Mint seen in Rohini but not found in Saket

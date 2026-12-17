"""Shelf scan: a brand's availability on Blinkit, Zepto and Instamart, by location.

Usage:
  python -m vendor_operator.shelfscan --brand Farmley --query makhana \
      [--locations "Saket, New Delhi" "Rohini, New Delhi" ...] \
      [--platforms blinkit zepto instamart] [--max-items 300] [--out shelfscan_out] \
      [--dry-run | --from-raw DIR]

--dry-run   print the vendor request and worst-case cost; spend nothing
--from-raw  rebuild the heat-map from a saved run's raw JSON (no API call)

Each live run writes OUT/<run_id>/{raw/*.json, heatmap.html, heatmap.md} and
appends to OUT/history.csv, so repeated runs build an availability time series.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .heatmap import append_history, build_grid, render_html, render_markdown
from .storefront import ACTORS, ApifyClient, Observation, ScanConfig, actor_input, estimate_cost_usd, normalize, scan

DEFAULT_LOCATIONS = (
    "Connaught Place, New Delhi", "Saket, New Delhi", "Lajpat Nagar, New Delhi",
    "Dwarka, New Delhi", "Sector 7, Rohini, Delhi 110085", "Karol Bagh, New Delhi",
    "Mayur Vihar, New Delhi", "Vasant Kunj, New Delhi", "Sector 18, Noida", "DLF Cyber City, Gurugram",
)


def _from_raw(raw_dir: Path, cfg: ScanConfig) -> tuple[Observation, ...]:
    out: list[Observation] = []
    for platform in cfg.platforms:
        second = raw_dir / f"{platform}_products.json"  # Zepto product-URL pass beats search
        f = second if second.exists() else raw_dir / f"{platform}.json"
        if f.exists():
            out.extend(normalize(platform, json.loads(f.read_text()), cfg.brand))
    return tuple(out)


def _write(run_dir: Path, obs: tuple[Observation, ...], brand: str) -> dict:
    grid = build_grid(obs)
    (run_dir / "heatmap.md").write_text(render_markdown(grid, brand))
    (run_dir / "heatmap.html").write_text(render_html(grid, brand))
    return {"run_dir": str(run_dir), "observations": len(obs),
            "out_of_stock_listings": grid.out_of_stock_total,
            "availability": {p: round(g.availability, 3) for p, g in grid.platforms.items()}}


def run(argv: list[str] | None = None) -> dict:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--brand", required=True)
    p.add_argument("--query", nargs="+", required=True)
    p.add_argument("--locations", nargs="+", default=list(DEFAULT_LOCATIONS))
    p.add_argument("--platforms", nargs="+", default=list(ACTORS), choices=list(ACTORS))
    p.add_argument("--max-items", type=int, default=300)
    p.add_argument("--out", default="shelfscan_out")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--from-raw")
    a = p.parse_args(argv)
    cfg = ScanConfig(a.brand, tuple(a.query), tuple(a.locations), tuple(a.platforms), a.max_items)

    if a.dry_run:
        return {"dry_run": True, "max_cost_usd": estimate_cost_usd(cfg),
                "requests": {pl: actor_input(pl, cfg) for pl in cfg.platforms}}

    out = Path(a.out)
    if a.from_raw:
        raw_dir = Path(a.from_raw)
        return _write(raw_dir.parent, _from_raw(raw_dir, cfg), cfg.brand)

    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_dir = out / run_id
    obs = scan(cfg, ApifyClient.from_env(), raw_dir=run_dir / "raw")
    append_history(out / "history.csv", obs, run_id)
    errors = sorted(f.name for f in (run_dir / "raw").glob("*.error.txt"))
    return {**_write(run_dir, obs, cfg.brand), "run_id": run_id, "platform_errors": errors}


def main() -> None:
    try:
        print(json.dumps(run(), indent=2))
    except (RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

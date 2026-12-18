"""`shelfguard`: one command for the whole product.

  shelfguard demo                      simulated brand, end to end, opens nothing
  shelfguard analyze EXPORT_DIR ...    rupees-found statement (+ --ledger, --html)
  shelfguard recheck EXPORT_DIR --ledger L   measured recovery on the next export
  shelfguard verify LEDGER             check a ledger file has not been edited
  shelfguard scan --brand B --query Q  public shelf heat-map (needs APIFY_TOKEN)
  shelfguard serve                     web app on http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import replace
from pathlib import Path

from . import __version__
from .analyze import build_parser as analyze_parser
from .analyze import run_cli as analyze_run
from .ingest import IngestError
from .journal import JournalError


def _demo(args: argparse.Namespace) -> int:
    from .analyze import _analyze
    from .htmlreport import to_html
    from .ingest import export_csv
    from .recovery import render_markdown
    from .simulate import generate

    out = Path(args.out)
    if (out / "ledger.jsonl").exists():
        raise SystemExit(f"{out} already has a demo ledger; pick another --out")
    ds, _ = generate(n_cities=4, stores_per_city=6, n_skus=8, hours=72, seed=3)
    # Illustrative margins so the value ladder shows: trade price 75%, unit cost 45% of MRP.
    ds = replace(ds, skus=tuple(replace(k, trade_price=round(k.price * 0.75, 2),
                                        unit_cost=round(k.price * 0.45, 2)) for k in ds.skus))
    export_csv(ds, out / "export")
    result, st = _analyze(out / "export", 24, None, None, None, 24.0, 200_000.0, out / "ledger.jsonl")
    md = render_markdown(st, brand="Demo brand (simulated data, illustrative margins)")
    (out / "statement.md").write_text(md, encoding="utf-8")
    (out / "statement.html").write_text(to_html(md, "Demo brand: rupees found"), encoding="utf-8")
    print(json.dumps({"statement": str(out / "statement.html"), "ledger": str(out / "ledger.jsonl"),
                      "stockouts": len(result["stockouts"]),
                      "total_found_inr": st.total_found_inr}, indent=2))
    return 0


def _recheck(args: argparse.Namespace) -> int:
    from .htmlreport import to_html
    from .recheck import recheck, render_markdown

    r = recheck(args.ledger, args.folder, window=args.window, mapping_path=args.mapping)
    md = render_markdown(r, args.brand)
    if args.report:
        Path(args.report).write_text(md, encoding="utf-8")
    if args.html:
        Path(args.html).write_text(to_html(md, f"{args.brand}: recovery check"), encoding="utf-8")
    print(md)
    return 0


def _verify(args: argparse.Namespace) -> int:
    from .journal import main as verify_main
    return verify_main([args.ledger])


def _serve(args: argparse.Namespace) -> int:
    from .server import make_server
    token = args.token or os.environ.get("SHELFGUARD_TOKEN")
    server = make_server(args.host, args.port, args.data, token)
    print(f"Shelf Guard on http://{args.host}:{server.server_port}  (data: {Path(args.data).resolve()})"
          + ("  [token required]" if token else ""), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="shelfguard", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"shelfguard {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("demo", help="run end to end on a simulated brand")
    d.add_argument("--out", default="shelfguard-demo")
    d.set_defaults(func=_demo)

    a = sub.add_parser("analyze", help="rupees-found statement from a folder of exports")
    analyze_parser(a)
    a.set_defaults(func=analyze_run)

    r = sub.add_parser("recheck", help="measured recovery against the last sealed statement")
    r.add_argument("folder", help="the newer export")
    r.add_argument("--ledger", required=True)
    r.add_argument("--window", type=int, default=None, help="default: same as the claim")
    r.add_argument("--mapping")
    r.add_argument("--brand", default="Your brand")
    r.add_argument("--report")
    r.add_argument("--html")
    r.set_defaults(func=_recheck)

    v = sub.add_parser("verify", help="check a ledger file is intact")
    v.add_argument("ledger")
    v.set_defaults(func=_verify)

    s = sub.add_parser("serve", help="web app for uploading exports")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--data", default="shelfguard-data")
    s.add_argument("--token", help="require this password (or set SHELFGUARD_TOKEN)")
    s.set_defaults(func=_serve)

    sub.add_parser("scan", help="public shelf heat-map; run `shelfguard scan --help`", add_help=False)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["scan"]:
        from .shelfscan import run as scan_run
        try:
            print(json.dumps(scan_run(argv[1:]), indent=2))
        except (RuntimeError, ValueError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (IngestError, JournalError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

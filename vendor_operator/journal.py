"""Persistent, append-only ledger on disk (JSONL), one sealed block per run.

Each run starts with a `run_header` entry that seals the SHA-256 of every input
file, the code version, the parameters and the time, *before* any finding is
written. Later entries chain onto it, and every run chains onto the last, so a
brand can check that a statement was produced from exactly these files by this
code, and that no earlier claim was edited afterwards.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Iterable

from .ledger import Entry, Ledger


class JournalError(Exception):
    pass


@dataclass(frozen=True)
class RunSeal:
    first_seq: int
    entries: int
    last_hash: str
    path: str


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def input_manifest(folder: str | Path, extra: Iterable[str | Path] = ()) -> list[dict]:
    """Hash every CSV in the export folder, plus any extra files (mapping, labels)."""
    root = Path(folder)
    if not root.is_dir():
        raise JournalError(f"input folder not found: {root}")
    files = sorted(root.glob("*.csv")) + [Path(p) for p in extra]
    missing = [str(p) for p in files if not p.is_file()]
    if missing:
        raise JournalError(f"input file not found: {', '.join(missing)}")
    return sorted(({"name": p.name, "bytes": p.stat().st_size, "sha256": _sha256(p)} for p in files),
                  key=lambda f: f["name"])


def current_code_version() -> str:
    """Git commit of the running code if available, else the package version."""
    here = Path(__file__).resolve().parent
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=here, capture_output=True,
                             text=True, timeout=5, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=here,
                               capture_output=True, text=True, timeout=5).stdout.strip()
        return f"git:{out}{'+dirty' if dirty else ''}"
    except (OSError, subprocess.SubprocessError):
        try:
            return f"pkg:{metadata.version('vendor-operator')}"
        except metadata.PackageNotFoundError:
            return "unknown"


def load(path: str | Path) -> Ledger:
    p = Path(path)
    if not p.exists():
        return Ledger()
    entries = []
    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
            entries.append(Entry(int(d["seq"]), str(d["payload"]), str(d["prev_hash"]), str(d["hash"])))
        except (ValueError, KeyError, TypeError) as exc:
            raise JournalError(f"{p.name}: line {n} is not a ledger entry ({exc})") from exc
    return Ledger(tuple(entries))


def _line(e: Entry) -> str:
    return json.dumps({"seq": e.seq, "prev_hash": e.prev_hash, "hash": e.hash, "payload": e.payload},
                      sort_keys=True)


def seal_run(path: str | Path, inputs: list[dict], payloads: Iterable[dict],
             code_version: str | None = None, params: dict | None = None,
             sealed_at: str | None = None) -> RunSeal:
    """Append one run (header + payloads) to the ledger file. Refuses a tampered file."""
    p = Path(path)
    existing = load(p)
    if not existing.verify():
        raise JournalError(f"{p.name}: chain does not verify, file may have been tampered with; "
                           "refusing to append")
    header = {
        "kind": "run_header",
        "inputs": inputs,
        "code_version": code_version or current_code_version(),
        "params": params or {},
        "sealed_at": sealed_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    ledger = existing.append(header)
    for payload in payloads:
        ledger = ledger.append(payload)
    new = ledger.entries[len(existing.entries):]
    p.parent.mkdir(parents=True, exist_ok=True)
    needs_newline = p.exists() and p.stat().st_size > 0 and not p.read_bytes().endswith(b"\n")
    with p.open("a", encoding="utf-8") as fh:
        if needs_newline:
            fh.write("\n")
        fh.writelines(_line(e) + "\n" for e in new)
    return RunSeal(first_seq=new[0].seq, entries=len(new), last_hash=new[-1].hash, path=str(p))


def verify_report(path: str | Path) -> dict:
    """Re-check a ledger file and list its runs. Used by the CLI and by brands."""
    led = load(path)
    runs = []
    for e in led.entries:
        body = json.loads(e.payload)
        if body.get("kind") == "run_header":
            runs.append({"seq": e.seq, "sealed_at": body.get("sealed_at"),
                         "code_version": body.get("code_version"),
                         "inputs": len(body.get("inputs", []))})
    return {"verified": led.verify(), "entries": len(led.entries), "runs": runs,
            "last_hash": led.entries[-1].hash if led.entries else None}


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(description="Verify a Shelf Guard ledger file.")
    p.add_argument("ledger")
    args = p.parse_args(argv)
    try:
        report = verify_report(args.ledger)
    except JournalError as exc:
        print(json.dumps({"verified": False, "error": str(exc)}))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["verified"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

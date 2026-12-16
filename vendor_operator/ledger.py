"""Append-only, hash-chained action ledger. Every action carries a rollback token."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace

GENESIS = "0" * 64


def _digest(seq: int, prev_hash: str, payload: str) -> str:
    return hashlib.sha256(f"{seq}|{prev_hash}|{payload}".encode()).hexdigest()


@dataclass(frozen=True)
class Entry:
    seq: int
    payload: str
    prev_hash: str
    hash: str

    @property
    def rollback_token(self) -> str:
        return f"rb-{self.hash[:16]}"

    def _replace_payload(self, payload: dict) -> "Entry":
        return replace(self, payload=json.dumps(payload, sort_keys=True))


@dataclass(frozen=True)
class Ledger:
    entries: tuple[Entry, ...] = ()

    def append(self, payload: dict) -> "Ledger":
        seq = len(self.entries)
        prev = self.entries[-1].hash if self.entries else GENESIS
        body = json.dumps(payload, sort_keys=True, default=str)
        return Ledger(self.entries + (Entry(seq, body, prev, _digest(seq, prev, body)),))

    def verify(self) -> bool:
        prev = GENESIS
        for seq, e in enumerate(self.entries):
            if e.seq != seq or e.prev_hash != prev or e.hash != _digest(seq, prev, e.payload):
                return False
            prev = e.hash
        return True

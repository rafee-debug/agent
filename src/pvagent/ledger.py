"""Append-only, hash-chained JSONL ledger of everything a campaign did.

Each entry stores the hash of the previous one, so an edited or deleted line
is detectable with `Ledger.verify()`.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def content_hash(obj: Any) -> str:
    return sha256_text(canonical_json(obj))


class Ledger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq = 0
        self._last_hash = GENESIS
        if self.path.exists():
            for entry in self.read():
                self._seq = entry["seq"]
                self._last_hash = entry["entry_hash"]

    def append(self, kind: str, payload: dict) -> dict:
        body = {
            "seq": self._seq + 1,
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "kind": kind,
            "payload": payload,
            "prev_hash": self._last_hash,
        }
        entry = {**body, "entry_hash": content_hash(body)}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(canonical_json(entry) + "\n")
        self._seq = entry["seq"]
        self._last_hash = entry["entry_hash"]
        return entry

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def verify(self) -> tuple[bool, str]:
        prev = GENESIS
        for index, entry in enumerate(self.read(), start=1):
            body = {key: entry[key] for key in ("seq", "ts", "kind", "payload", "prev_hash")}
            if entry["seq"] != index:
                return False, f"entry {index}: sequence number is {entry['seq']}"
            if entry["prev_hash"] != prev:
                return False, f"entry {index}: chain broken"
            if content_hash(body) != entry["entry_hash"]:
                return False, f"entry {index}: content does not match its hash"
            prev = entry["entry_hash"]
        return True, "ok"

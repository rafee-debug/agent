"""The locked target and the locked published reproduction cases.

Both files were committed before any simulation code existed. Their hashes are
recorded twice: in benchmarks/LOCKS.sha256 and in the constants below. Changing
the target therefore takes three visible edits, and every gate result and
ledger entry that carries the old hash stops counting.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .paths import repo_root

TARGET_FILE = "TARGET.lock.json"
CASES_FILE = "benchmarks/published_cases.json"
HASH_FILE = "benchmarks/LOCKS.sha256"

EXPECTED_SHA256 = {
    TARGET_FILE: "ae26ef1b317bd472380abbabb3d18417a89c84e45470000683f090c28ded770c",
    CASES_FILE: "096afe8a3aef400f5a121a89733407c55778f0e956ba4130bdbec862cc16e317",
}


class LockError(RuntimeError):
    """A locked file is missing or does not match its recorded hash."""


@dataclass(frozen=True)
class Locks:
    target: dict
    target_sha256: str
    cases: dict
    cases_sha256: str

    def case(self, case_id: str) -> dict:
        for case in self.cases["cases"]:
            if case["id"] == case_id:
                return case
        raise KeyError(f"unknown published case: {case_id}")

    def lookup_case(self, case_id: str) -> dict:
        for case in self.cases["lookup_cases"]:
            if case["id"] == case_id:
                return case
        raise KeyError(f"unknown lookup case: {case_id}")

    def tolerances(self, case: dict) -> dict:
        return {**self.cases["default_tolerances"], **case.get("tolerances", {})}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _recorded_hashes(root: Path) -> dict[str, str]:
    recorded = {}
    for line in (root / HASH_FILE).read_text().splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            recorded[name.strip()] = digest
    return recorded


def verify_locks(root: Path | None = None) -> dict[str, str]:
    """Return the verified hashes, or raise LockError naming the mismatch."""
    root = root or repo_root()
    recorded = _recorded_hashes(root)
    actual = {}
    for name, expected in EXPECTED_SHA256.items():
        path = root / name
        if not path.is_file():
            raise LockError(f"locked file missing: {name}")
        digest = sha256_file(path)
        if digest != expected:
            raise LockError(f"{name} does not match the hash fixed in pvagent.locks")
        if recorded.get(name) != digest:
            raise LockError(f"{name} does not match {HASH_FILE}")
        actual[name] = digest
    return actual


@lru_cache(maxsize=4)
def _load(root: str) -> Locks:
    base = Path(root)
    hashes = verify_locks(base)
    return Locks(
        target=json.loads((base / TARGET_FILE).read_text()),
        target_sha256=hashes[TARGET_FILE],
        cases=json.loads((base / CASES_FILE).read_text()),
        cases_sha256=hashes[CASES_FILE],
    )


def load_locks(root: Path | None = None) -> Locks:
    return _load(str(root or repo_root()))

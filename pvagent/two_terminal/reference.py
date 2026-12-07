"""Pinned open reference and units."""
import json
from pathlib import Path
import numpy as np

from ..physics import ROOT, digest

REF = ROOT / "tandem-reference"
LOCK = ROOT / "protocol" / "tandem-v1.json"
LABEL = "Computational candidate screening"


def protocol():
    manifest = REF / "source-hashes.json"
    if digest(LOCK) != "d6c081f9e06ae91d141cddff1c94660fa2fd613af8c1f2cc137a5d2fd9173d72":
        raise ValueError("Reproduction protocol changed")
    if digest(manifest) != "c6331de22ec2c8879636f280b2ecd3504295a1656c38c55345cc4d31728f1e97":
        raise ValueError("Reference manifest changed")
    for name, expected in json.loads(manifest.read_text()).items():
        if digest(REF / name) != expected:
            raise ValueError(f"Reference bytes changed in {name}")
    return json.loads(LOCK.read_text())


def layers(p, thickness):
    return {**p["layers_nm"], "CsSnBr3": thickness}


def numeric_pairs(path):
    rows = []
    for line in Path(path).read_text("latin1").splitlines():
        try:
            x, y = map(float, line.split())
        except ValueError:
            continue
        rows.append((x, y))
    a = np.array(rows)
    if a.ndim != 2 or not np.isfinite(a).all():
        raise ValueError(f"Invalid numeric data in {path}")
    return a


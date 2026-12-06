"""Rebuild the bundled optical constants in src/pvagent/data/nk from their public sources.

The CSV files are committed, so this script is only needed to audit or refresh
them. Sources are pinned: a commit of the refractiveindex.info database (CC0)
and a figshare file with its MD5 (CC BY 4.0).

    python scripts/fetch_optical_data.py
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from urllib.parse import quote

import httpx
import yaml

RII_COMMIT = "e6d15e364f70de1cad8a96a20f75689f2fba8b21"
RII_BASE = f"https://raw.githubusercontent.com/polyanskiy/refractiveindex.info-database/{RII_COMMIT}/database/data/"
OUT = Path(__file__).resolve().parents[1] / "src" / "pvagent" / "data" / "nk"

RII_DATASETS = {
    "MgF2_RodriguezDeMarcos2017": "main/MgF2/nk/Rodriguez-de Marcos.yml",
    "ITO_Minenkov2024_glass": "other/mixed crystals/In2O3-SnO2/nk/Minenkov-glass.yml",
    "Si_Green2008": "main/Si/nk/Green-2008.yml",
    "Ag_JohnsonChristy1972": "main/Ag/nk/Johnson.yml",
}
MANZOOR_URL = "https://ndownloader.figshare.com/files/12269348"
MANZOOR_MD5 = "416600098605d2da0e82b879835c1d67"
MANZOOR_COLUMNS = {
    "Perovskite_Cs25Br20_Manzoor2018": 0,
    "Perovskite_Cs17Br17_Manzoor2018": 3,
    "Perovskite_MAPbI3_Manzoor2018": 6,
}


def write_csv(name: str, rows: list[tuple[float, float, float]]) -> dict:
    rows = sorted(rows)
    path = OUT / f"{name}.csv"
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["wavelength_nm", "n", "k"])
        for wl, n, k in rows:
            writer.writerow([f"{wl:.4f}", f"{n:.6g}", f"{k:.6g}"])
    return {
        "file": path.name,
        "points": len(rows),
        "range_nm": [rows[0][0], rows[-1][0]],
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def from_refractiveindex(client: httpx.Client, name: str, rel_path: str) -> dict:
    url = RII_BASE + quote(rel_path)
    doc = yaml.safe_load(client.get(url).raise_for_status().text)
    rows = []
    for block in doc["DATA"]:
        if block["type"] != "tabulated nk":
            raise ValueError(f"{name}: unsupported data block {block['type']!r}")
        for line in block["data"].strip().splitlines():
            wl_um, n, k = (float(x) for x in line.split()[:3])
            rows.append((wl_um * 1000.0, n, k))
    meta = write_csv(name, rows)
    meta.update(
        source="refractiveindex.info database",
        url=url,
        license="CC0-1.0",
        reference=" ".join(str(doc.get("REFERENCES", "")).split()),
        comments=" ".join(str(doc.get("COMMENTS", "")).split()),
    )
    return meta


def from_manzoor(client: httpx.Client) -> dict[str, dict]:
    raw = client.get(MANZOOR_URL, follow_redirects=True).raise_for_status().content
    if hashlib.md5(raw).hexdigest() != MANZOOR_MD5:
        raise ValueError("figshare file changed: MD5 mismatch")
    table = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    out = {}
    for name, col in MANZOOR_COLUMNS.items():
        rows = []
        for record in table[3:]:
            try:
                rows.append((float(record[col]), float(record[col + 1]), float(record[col + 2])))
            except (ValueError, IndexError):
                continue
        meta = write_csv(name, rows)
        meta.update(
            source="figshare, doi:10.6084/m9.figshare.6728993.v1 (Data File 1.csv)",
            url=MANZOOR_URL,
            license="CC BY 4.0",
            reference=(
                "S. Manzoor, J. Hausele, K. A. Bush, A. F. Palmstrom, J. Carpenter, Z. J. Yu, S. F. Bent, "
                "M. D. McGehee, Z. C. Holman, 'Optical modeling of wide-bandgap perovskite and perovskite/silicon "
                "tandem solar cells using complex refractive indices for arbitrary-bandgap perovskite absorbers', "
                "Opt. Express 26, 27441-27460 (2018), doi:10.1364/OE.26.027441"
            ),
            comments="Spectroscopic ellipsometry and spectrophotometry; values reformatted to CSV without modification.",
        )
        out[name] = meta
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    sources: dict[str, dict] = {}
    with httpx.Client(timeout=60) as client:
        for name, rel_path in RII_DATASETS.items():
            sources[name] = from_refractiveindex(client, name, rel_path)
        sources.update(from_manzoor(client))
    manifest = {"refractiveindex_info_commit": RII_COMMIT, "datasets": dict(sorted(sources.items()))}
    (OUT / "SOURCES.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    for name, meta in manifest["datasets"].items():
        print(f"{name}: {meta['points']} points, {meta['range_nm'][0]:.0f}-{meta['range_nm'][1]:.0f} nm")


if __name__ == "__main__":
    main()

"""Check the locked April reference for physical consistency before simulating."""
from hashlib import sha256
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def checked(path, expected):
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"Locked input changed: {path.name}")
    return data


def audit():
    protocol = json.loads(checked(HERE.parent / "protocol/tandem-v2.json",
                                  "3325929808679fabf622d70a17e21bd825d91f154bc407a98f50c9c85168d3d4"))
    sources = json.loads(checked(HERE / "source-hashes.json",
                                 "8c237bc365916dac8bd75ec05804ceaaa810561c4980f9487133104b9181adb6"))
    for name, expected in sources.items():
        checked(HERE / name, expected)
    rows = json.loads((HERE / "table-2.json").read_bytes())["published"]
    tol = protocol["absolute_tolerances"]
    diagnostics = {}
    for cell, row in rows.items():
        def pce(offset):
            v, j, ff = [row[k] + offset * tol[k] for k in ("voc_V", "jsc_mA_cm2", "ff_pct")]
            return v * j * ff * 10 / protocol["incident_W_m2"]

        implied = [pce(-1), pce(1)]
        required = [row["pce_pct"] - tol["pce_pct"], row["pce_pct"] + tol["pce_pct"]]
        diagnostics[cell] = {"implied_pce_pct": pce(0), "implied_interval_pct": implied,
                             "required_interval_pct": required,
                             "overlap": max(implied[0], required[0]) <= min(implied[1], required[1])}
    possible = all(r["overlap"] for r in diagnostics.values())
    return {"label": "Computational candidate screening", "reference": protocol["id"],
            "status": "REFERENCE_REQUIRES_REVIEW" if possible else "REFERENCE_METRICS_INCONSISTENT",
            "numerical_reproduction_performed": False, "screening_target": None, "checks": diagnostics}


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))

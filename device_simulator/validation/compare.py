"""Extract native output tables and compare at their reported physical coordinates."""

import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from helioloop_device import Device, Project, LinearResponse, metrics, sweep, save_table

HERE = Path(__file__).resolve().parent


def table(path, marker):
    text = path.read_text("latin1")
    rows = text.splitlines()
    index = next(i for i, row in enumerate(rows) if row.lstrip().startswith(marker))
    values = []
    for row in rows[index + 1 :]:
        try:
            nums = list(map(float, row.split()))
        except ValueError:
            if values:
                break
            continue
        if not nums:
            if values:
                break
            continue
        values.append(nums)
    if not values:
        raise ValueError(f"No data in {path}")
    return np.array(values)


def extract(raw, out):
    out.mkdir(exist_ok=True, parents=True)
    for src in raw.iterdir():
        if not src.is_dir():
            continue
        p = Project.load(src / "project.json")
        iv = table(src / "case.iv", "v(V)")[:, :2]
        cv = table(src / "case.cv", "v(V)")[:, :3]
        cf = table(src / "case.cf", "f(Hz)")[:, :3]
        eb = table(src / "case.eb", "i\t")
        if not p.spectrum and np.any(eb[:,18] != 0):
            raise ValueError("Dark-profile reference contains optical generation")
        if (
            len(iv) != 40
            or len(cv) != 7
            or len(cf) != 7
            or np.any(np.diff(iv[:, 0]) <= 0)
        ):
            raise ValueError(
                f"Incomplete or interleaved native measurements in {src.name}"
            )
        raw_hashes = {
            f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in src.glob("case.*")
        }
        provenance = json.loads((src / "provenance.json").read_text())
        dest = out / src.name
        dest.mkdir(exist_ok=True)
        p.save(dest / "project.json")
        (dest / "provenance.json").write_text(
            json.dumps(dict(provenance, export_sha256=raw_hashes), indent=2)
        )
        np.savez_compressed(
            dest / "native.npz",
            iv=iv,
            cv=cv,
            cf=cf,
            profile=eb[:, [1, 3, 4, 5, 6, 7, 8, 12, 13, 14, 18, 19]],
        )


def extract_reflected(raw, out):
    for src in raw.iterdir():
        if not src.is_dir():
            continue
        dest = out / src.name
        cv = table(src / "case.cv", "v(V)")[:, :3]
        cf = table(src / "case.cf", "f(Hz)")[:, :3]
        qe = table(src / "case.qe", "lambda(nm)")[:, :2]
        if len(cv) != 7 or len(cf) != 7 or len(qe) != 19:
            raise ValueError("Incomplete reflected run")
        provenance = json.loads((src / "provenance.json").read_text())
        provenance["export_sha256"] = {
            f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in src.glob("case.*")
        }
        (dest / "reflected_provenance.json").write_text(
            json.dumps(provenance, indent=2)
        )
        np.savez_compressed(dest / "reflected.npz", cv=cv, cf=cf, qe=qe)


def compare(folder):
    p = Project.load(folder / "project.json")
    d = Device(p)
    raw = np.load(folder / "native.npz")
    iv, cv, cf, eb = (raw[k] for k in ("iv", "cv", "cf", "profile"))
    curve, states = sweep(d, iv[:, 0])
    native = np.c_[iv[:, 0], iv[:, 1] * 1e-3]
    jdiff = curve[:, 1] - native[:, 1]
    report = {
        "native_points": len(iv),
        "terminal_curve_rmse_A_cm2": float(np.sqrt(np.mean(jdiff**2))),
        "terminal_curve_max_abs_A_cm2": float(np.max(abs(jdiff))),
        "max_current_spread_A_cm2": float(max(np.ptp(d.currents(s)) for s in states)),
    }
    if d.incident:
        for name, mat in (("python", curve), ("scaps", native)):
            report[name] = metrics(mat, d.incident)
        report["generating_range_max_abs_A_cm2"] = float(
            np.max(abs(jdiff[native[:, 1] <= 0]))
        )
    state = states[0]
    nodes, edges = d.profile(state)
    # SCAPS band energies refer to EF(left metal); the Python fields use the same zero.
    pos = nodes["x_um"]
    for col, key in enumerate(
        ("Ec_eV", "Efn_eV", "Efp_eV", "Ev_eV", "n_cm3", "p_cm3"), 1
    ):
        calc = nodes[key]
        ref = np.interp(pos, eb[:, 0], eb[:, col])
        if col < 5:
            report[key + "_rms"] = float(np.sqrt(np.mean((calc - ref) ** 2)))
        else:
            report[key + "_rms_log10"] = float(
                np.sqrt(np.mean((np.log10(calc / ref)) ** 2))
            )
    for col, key in ((10, "generation_cm3_s"), (11, "recombination_cm3_s")):
        ref = np.interp(pos, eb[:, 0], eb[:, col])
        w = d.width
        den = abs(ref) @ w
        report[key + "_relative_integrated_L1"] = (
            float(abs(nodes[key] - ref) @ w / den) if den else None
        )
    ac = LinearResponse(d, state)
    freq = cf[:, 0]
    yc = np.array([ac.admittance(f) for f in freq])
    capf = yc.imag / (2 * np.pi * freq) * 1e9
    _, scv = sweep(d, cv[:, 0])
    yv = np.array([LinearResponse(d, s).admittance(1e5) for s in scv])
    capv = yv.imag / (2 * np.pi * 1e5) * 1e9
    report.update(
        Cf_max_abs_nF_cm2=float(np.max(abs(capf - cf[:, 1]))),
        Cv_max_abs_nF_cm2=float(np.max(abs(capv - cv[:, 1]))),
        C_100kHz_nF_cm2=[float(capf[4]), float(cf[4, 1])],
        eqe_650nm=float(ac.eqe([650.0])[0]),
    )
    if (folder / "reflected.npz").exists():
        mirror = np.load(folder / "reflected.npz")
        cv2, cf2, qe = mirror["cv"], mirror["cf"], mirror["qe"]
        np.testing.assert_allclose(freq, cf2[:, 0])
        np.testing.assert_allclose(cv[:, 0], cv2[:, 0])
        predicted = LinearResponse(d, d.equilibrium()).eqe(qe[:, 0])
        report["reflected_C_100kHz_nF_cm2"] = float(cf2[4, 1])
        report["reflected_Cf_max_abs_nF_cm2"] = float(np.max(abs(capf - cf2[:, 1])))
        report["reflected_Cv_max_abs_nF_cm2"] = float(np.max(abs(capv - cv2[:, 1])))
        report["EQE_max_abs_fraction"] = float(np.max(abs(predicted - qe[:, 1] / 100)))
        save_table(
            folder / "qe.csv",
            dict(
                wavelength_nm=qe[:, 0],
                python_fraction=predicted,
                scaps_fraction=qe[:, 1] / 100,
            ),
        )
        save_table(
            folder / "reflected_cv.csv",
            dict(bias_V=cv[:, 0], python_nF_cm2=capv, scaps_nF_cm2=cv2[:, 1]),
        )
        save_table(
            folder / "reflected_cf.csv",
            dict(frequency_Hz=freq, python_nF_cm2=capf, scaps_nF_cm2=cf2[:, 1]),
        )
    save_table(
        folder / "jv.csv",
        dict(bias_V=iv[:, 0], python_A_cm2=curve[:, 1], scaps_A_cm2=native[:, 1]),
    )
    save_table(
        folder / "cf.csv",
        dict(
            frequency_Hz=freq,
            python_nF_cm2=capf,
            scaps_nF_cm2=cf[:, 1],
            python_S_cm2=yc.real,
            scaps_S_cm2=cf[:, 2],
        ),
    )
    save_table(
        folder / "cv.csv",
        dict(
            bias_V=cv[:, 0],
            python_nF_cm2=capv,
            scaps_nF_cm2=cv[:, 1],
            python_S_cm2=yv.real,
            scaps_S_cm2=cv[:, 2],
        ),
    )
    (folder / "comparison.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n"
    )
    print(
        folder.name,
        report.get("python", {}).get("Voc_V"),
        report["C_100kHz_nF_cm2"],
        flush=True,
    )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--reflected", type=Path)
    parser.add_argument("--data", type=Path, default=HERE / "data")
    args = parser.parse_args()
    if args.raw:
        extract(args.raw, args.data)
    if args.reflected:
        extract_reflected(args.reflected, args.data)
    for file in sorted(args.data.glob("*/native.npz")):
        compare(file.parent)

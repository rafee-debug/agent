"""One-sun terminal-loss models. Currents in saved curves are positive in generation."""
import hashlib
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from openpyxl import load_workbook
from scipy.constants import Boltzmann, elementary_charge
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "reference"
CURVE = REF / "Pb0.5Sn0.5I2.xlsx"
DECK = REF / "published.scaps"
LOCK = ROOT / "protocol" / "benchmark-device-v1.json"
EXPECTED = {
    LOCK: "3a0a5efc19782267e20d29dd3f813a321048724b9d9d95fbd081534263c0ac20",
    CURVE: "97a8fefe5851455fd0a6e2771d0c5147d34f13bdd8defc930508f21f2179d9e9",
    DECK: "086e76acfdd330e69eac0732ea07a8286729d13879ab675f3dc617c07d3fc161",
}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_inputs():
    for path, expected in EXPECTED.items():
        if digest(path) != expected:
            raise ValueError(f"Locked input changed: {path.name}")


def operating_points(voltage, current, incident=1000):
    """Interpolate the two intercepts. Maximize the sampled delivered power."""
    v, j = np.asarray(voltage, dtype=float), np.asarray(current, dtype=float)
    if (v.ndim != 1 or j.shape != v.shape or len(v) < 10
            or not np.all(np.isfinite([v, j])) or not np.all(np.diff(v) > 0)
            or not v[0] <= 0 < v[-1] or not incident > 0):
        raise ValueError("Invalid J-V series, units or illumination")
    crossings = np.flatnonzero((j[:-1] > 0) & (j[1:] <= 0) & (v[1:] > 0))
    if len(crossings) != 1:
        raise ValueError("Expected one positive-voltage open-circuit crossing")
    i = crossings[0]
    voc = v[i] + j[i] * (v[i+1] - v[i]) / (j[i] - j[i+1])
    jsc = np.interp(0, v, j)
    power = np.where((v >= 0) & (j >= 0), v * j, -np.inf)
    m = np.argmax(power)
    ff = 100 * power[m] / (voc * jsc)
    # V * mA/cm2 = mW/cm2. Multiply by ten to obtain W/m2.
    eta = 1000 * power[m] / incident
    if not (jsc > 0 and 0 < ff < 100 and 0 < eta < 100):
        raise ValueError("Nonphysical operating points")
    return dict(voc_V=float(voc), jsc_mA_cm2=float(jsc), ff_pct=float(ff),
                pce_pct=float(eta), vmpp_V=float(v[m]), jmpp_mA_cm2=float(j[m]))


def calibration(protocol):
    """Fit only the unmasked points on the generating/near-forward branch."""
    book = load_workbook(CURVE, data_only=True, read_only=True)
    try:
        data = [(v, j) for v, j, *_ in book.active.values
                if isinstance(v, (int, float)) and isinstance(j, (int, float))]
    finally:
        book.close()
    v, j = np.array(data).T
    # Only a narrow forward-bias span is relevant to power delivery. The three
    # performance landmarks and all author-provided summary rows are held out.
    mask = (v >= -0.16) & (v <= 0.77)
    for lo, hi in [(-0.04, 0.04), (0.47, 0.57), (0.66, 0.73)]:
        mask &= (v < lo) | (v > hi)
    v, j = v[mask], j[mask] * 10  # published sign convention, A/m2
    vj = v - j * protocol["reference_rs_ohm_cm2"] * 1e-4
    vt = Boltzmann * protocol["temperature_K"] / elementary_charge

    def residual(p):
        log_j01, log_j02, n2, conductance, photocurrent = p
        return (np.exp(log_j01) * np.expm1(vj / vt)
                + np.exp(log_j02) * np.expm1(vj / (n2 * vt))
                + conductance * vj - photocurrent - j)

    fit = least_squares(residual, [-24, -10, 2, 60, 228],
                        bounds=([-65, -65, 1.1, 0.001, 10],
                                [0, 3, 6, 350, 500]), max_nfev=3000)
    if not fit.success:
        raise RuntimeError(f"Calibration failed: {fit.message}")
    a, b, n, g, jl = fit.x
    return dict(j01=float(np.exp(a)), j02=float(np.exp(b)), n1=1.0, n2=float(n),
                R_shunt=float(1/g), jsc=float(jl), fitted_points=len(j),
                fit_rmse_mA_cm2=float(np.sqrt(np.mean(fit.fun**2))/10))


def write_curve(folder, voltage, current):
    np.savetxt(folder / "curve.csv", np.column_stack((voltage, current)),
               delimiter=",", header="voltage_V,delivered_mA_cm2", comments="")


def solcore_run(rs, protocol, folder, supplied_parameters=None):
    from solcore.solar_cell import SolarCell
    from solcore.structure import Junction
    from solcore.solar_cell_solver import solar_cell_solver

    fit = calibration(protocol) if supplied_parameters is None else supplied_parameters
    params = {k: fit[k] for k in ("j01", "j02", "n1", "n2", "R_shunt", "jsc")}
    cell = SolarCell([Junction(kind="2D", **params)], T=protocol["temperature_K"],
                     R_series=rs*1e-4)
    solar_cell_solver(cell, "iv", user_options={
        "light_iv": True, "mpp": True, "optics_method": None,
        "voltages": np.linspace(-0.10, 0.86, 1921),
        "internal_voltages": np.linspace(-0.25, 1.0, 5001),
    })
    voltage, delivered = cell.iv["IV"]
    current = np.asarray(delivered)/10
    write_curve(folder, voltage, current)
    return {"metrics": operating_points(voltage, current, protocol["incident_W_m2"]),
            "parameters": fit, "kind": "Solcore 2D, effective one-sun equivalent circuit"}


def scaps_curve(path, protocol):
    from pyscaps.iv import import_iv_data
    raw = path.read_text(encoding="latin1")
    for pattern, expected in [(r"Temperature\s+([\d.]+)\s+K", protocol["temperature_K"]),
                              (r"Incident power on solar cell structure\s+([\d.]+)\s+mW/cm2",
                               protocol["incident_W_m2"]/10)]:
        m = re.search(pattern, raw)
        if not m or not math.isclose(float(m[1]), expected, abs_tol=1e-5):
            raise ValueError("SCAPS temperature or incident power differs from protocol")
    if "AM1_5G 1 sun.spe" not in raw or "Calculation under illumination" not in raw:
        raise ValueError("Unexpected SCAPS spectrum or illumination")
    if "solar cell parameters deduced from calculated IV-curve:" not in raw:
        raise ValueError("SCAPS output lacks its completed operating-point summary")
    frame = import_iv_data(path, remove_header_units=False)
    return frame.index.to_numpy(dtype=float), -frame["jtot(mA/cm2)"].to_numpy()


def scaps_run(rs, protocol, folder, installation, deck_path=DECK):
    """Use an isolated copy so shared SCAPS settings/results cannot collide."""
    if os.name != "nt":
        raise RuntimeError("SCAPS-1D execution requires Windows")
    exe = Path(installation).resolve()
    if not exe.is_file() or exe.name.lower() != "scaps3312.exe":
        raise RuntimeError("Supply SCAPS_EXE pointing to a working SCAPS 3.3.12 installation")
    source = Path(deck_path).read_bytes()
    if not re.search(rb"(?m)^Series resistance\s*:\s*1\s", source):
        raise ValueError("Enable the terminal series resistance in the supplied SCAPS deck")
    # File-format units are explicit. Preserve every other device parameter.
    deck, changes = re.subn(rb"(?m)^(Rs \[Ohm.m2\] :\s*)[\d.eE+-]+",
                            lambda m: m[1] + f"{rs*1e-4:.8e}".encode(), source)
    if changes != 1:
        raise ValueError("Expected one enabled terminal series resistance in the deck")
    (folder / "device.scaps").write_bytes(deck)
    script = """// SCAPS script
set quitscript.quitSCAPS
set script_display_mode.fully_suppressed
load allscapssettingsfile pvcase.scaps
clear actions
action iv.doiv
action iv.startV -0.20
action iv.stopV 0.90
action iv.increment 0.005
action iv.continueafterVoc
action light
calculate singleshot
save results.iv pvrun.iv
set quitscript.quitSCAPS
"""
    (folder / "agent.script").write_text(script, encoding="ascii")
    fingerprint = {p.name: digest(p) for p in [exe, exe.parent / "Scapsdll.dll",
                   exe.parent / "spectrum" / "AM1_5G 1 sun.spe",
                   exe.parent / "scriptdescription3312.txt"]}
    with tempfile.TemporaryDirectory(prefix="pvscaps_") as tmp:
        base = Path(tmp)
        # Stage distribution files privately; never copy the user's prior results.
        for p in exe.parent.iterdir():
            if p.is_file() and p.suffix.lower() in (".dll", ".uir", ".txt", ".exe"):
                if p.suffix.lower() != ".exe" or p == exe:
                    shutil.copy2(p, base / p.name)
        for name in ("def", "script", "results", "spectrum", "absorption", "filter",
                     "generation", "grading", "materials", "occupation", "optcapt",
                     "scaling", "measurements"):
            if name != "results" and (exe.parent / name).is_dir():
                shutil.copytree(exe.parent / name, base / name)
            else:
                (base / name).mkdir()
        shutil.copy2(folder / "device.scaps", base / "def/pvcase.scaps")
        shutil.copy2(folder / "agent.script", base / "script/pvcase.script")
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        process = subprocess.run([str(base / exe.name), "pvcase.script"], cwd=base,
                                 timeout=90, startupinfo=startup)
        if process.returncode not in (0, 6):
            raise RuntimeError(f"Unexpected SCAPS exit status {process.returncode}")
        if not (base / "results/pvrun.iv").is_file():
            raise RuntimeError(f"SCAPS produced no fresh curve (exit {process.returncode})")
        raw = folder / "SCAPS.iv"
        shutil.copy2(base / "results/pvrun.iv", raw)
    voltage, delivered = scaps_curve(raw, protocol)
    write_curve(folder, voltage, delivered)
    return {"metrics": operating_points(voltage, delivered, protocol["incident_W_m2"]),
            "process_exit_code": process.returncode,
            "engine_files_sha256": fingerprint, "kind": "SCAPS-1D drift-diffusion"}


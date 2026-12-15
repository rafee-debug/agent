"""Audit measured perovskite–silicon tandem curves and simulate spectral current balance."""
import argparse
import hashlib
import io
import json
from pathlib import Path
from urllib.request import urlopen

import numpy as np
from openpyxl import load_workbook
from scipy.constants import c, e, h

INPUTS = {
    "artuk-source.xlsx": (
        "https://static-content.springer.com/esm/art%3A10.1038%2Fs41467-025-63673-y/"
        "MediaObjects/41467_2025_63673_MOESM4_ESM.xlsx",
        "086eaa8904e305b707e5b57462c9bb7b18bd6ba26ac294e04fca284a8ac4b52f",
    ),
    "ASTMG173.csv": (
        "https://raw.githubusercontent.com/nano-sippe/pv_tandem/"
        "cafb1f8e6527f5bd2f6ec910ec7a8cd62ef5956e/pv_tandem/data/ASTMG173.csv",
        "a95c37761531e31da4fb8e00110c4caa1e5946bdc3408bce6d3b9fbb9b610168",
    ),
}
PAPER = "10.1038/s41467-025-63673-y"
PUBLISHED_EQE_CURRENT = np.array([20.90, 20.33])
CURRENT_TOLERANCE = 0.55
IRRADIANCE = 1000.0


def source(filename, directory):
    url, digest = INPUTS[filename]
    if directory is not None:
        raw = (directory / filename).read_bytes()
    else:
        with urlopen(url, timeout=45) as response:
            raw = response.read()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"Source bytes changed: {filename}")
    return raw


def table(book, sheet):
    return np.asarray([row for row in list(book[sheet].values)[1:]
                       if all(isinstance(x, (int, float)) for x in row)])


def operating_points(voltage, current):
    if not np.all(np.diff(voltage) > 0) or not voltage[0] < 0 < voltage[-1]:
        raise ValueError("J–V curve does not cover short circuit")
    indices = np.flatnonzero((current[:-1] > 0) & (current[1:] <= 0))
    if len(indices) != 1:
        raise ValueError("J–V curve does not have one open-circuit crossing")
    i = indices[0]
    voc = np.interp(0, current[i:i+2][::-1], voltage[i:i+2][::-1])
    jsc = np.interp(0, voltage, current)
    power = voltage * current
    impp = np.argmax(np.where((voltage >= 0) & (current >= 0), power, -np.inf))
    pce = power[impp] * 1000 / IRRADIANCE
    return dict(voc_V=voc, jsc_mA_cm2=jsc, ff_pct=100*power[impp]/(voc*jsc),
                sampled_pce_pct=pce, vmpp_V=voltage[impp], jmpp_mA_cm2=current[impp])


def integrate_current(wavelength, irradiance, eqe):
    # Gaussian quadrature exactly integrates the cubic product of linear EQE,
    # linear irradiance and wavelength on each combined-grid interval.
    width = np.diff(wavelength)
    mid = (wavelength[1:] + wavelength[:-1]) / 2
    nodes = (mid[:, None] + width[:, None] * np.array([-1, 1]) / (2*np.sqrt(3))).ravel()
    weight = np.repeat(width / 2, 2)
    spectrum = np.interp(nodes, wavelength, irradiance)
    response = np.array([np.interp(nodes, wavelength, curve) for curve in eqe])
    return np.sum(response * weight * spectrum * nodes, axis=1) * e*1e-10/(h*c)


def run(output, inputs=None):
    workbook, astm = (source(name, inputs) for name in INPUTS)
    with io.BytesIO(workbook) as handle:
        book = load_workbook(handle, read_only=True, data_only=True)
        try:
            jv = table(book, "Figure-3(a)")
            eqe_data = table(book, "Figure-3(d)")
        finally:
            book.close()
    # The workbook duplicates a scan label in 3a and mislabels the third 3d
    # column. Keep scan column order and verify the top + bottom = sum identity.
    nm, top, silicon, total = eqe_data.T
    if not np.allclose(top + silicon, total, rtol=0, atol=2e-12):
        raise ValueError("The two EQE columns do not sum to the archived total")
    if np.any(np.diff(nm) <= 0) or np.any((eqe_data[:, 1:3] < 0) | (eqe_data[:, 1:3] > 1)):
        raise ValueError("Invalid EQE domain")
    grid, watts = np.loadtxt(io.BytesIO(astm), delimiter=";", skiprows=1, usecols=(0, 2)).T
    # Extrapolate zero EQE outside the recorded domain by limiting the
    # integration domain explicitly, avoiding artificial EQE endpoint ramps.
    full_power = np.trapezoid(watts, grid)
    wavelength = np.union1d(nm, grid[(grid >= nm[0]) & (grid <= nm[-1])])
    spectrum = np.interp(wavelength, grid, watts) * IRRADIANCE / full_power
    eqe = np.array([np.interp(wavelength, nm, q) for q in (top, silicon)])
    curr = integrate_current(wavelength, spectrum, eqe)
    trap = np.trapezoid(eqe * spectrum * wavelength * e*1e-10/(h*c), wavelength)
    if np.max(np.abs(curr - trap)) > 0.005:
        raise ValueError("Independent quadratures disagree")

    # Transfer front illumination power between two fixed bands. Use samples
    # at zero mask outside each band and piecewise-linear interpolation.
    visible = spectrum * ((wavelength >= 450) & (wavelength <= 600))
    infrared = spectrum * ((wavelength >= 850) & (wavelength <= 1000))
    direction = infrared/np.trapezoid(infrared, wavelength) - visible/np.trapezoid(visible, wavelength)
    delta = integrate_current(wavelength, direction, eqe)
    matched = (curr[0] - curr[1]) / (delta[1] - delta[0])
    transfers = np.unique(np.r_[np.arange(-20.0, 21.0), matched])
    if np.min(spectrum + transfers[:, None] * direction) < 0:
        raise ValueError("Spectral transfer produced negative irradiance")
    rows = curr + transfers[:, None] * delta
    if abs(np.trapezoid(direction, wavelength)) > 1e-10:
        raise ValueError("Spectral transfer changed incident power")

    voltage = jv[:, 0]
    delivered = -jv[:, 1:]
    metrics = [operating_points(voltage, col) for col in delivered.T]
    report = {
        "reference_doi": PAPER, "irradiance_W_m2": IRRADIANCE,
        "raw_astm_irradiance_W_m2": full_power,
        "source_hashes_sha256": {name: value[1] for name, value in INPUTS.items()},
        "terminal_jv_by_workbook_column": {"B": metrics[0], "C": metrics[1]},
        "eqe_current_mA_cm2": dict(zip(("perovskite", "silicon"), curr)),
        "published_eqe_current_mA_cm2": dict(zip(("perovskite", "silicon"), PUBLISHED_EQE_CURRENT)),
        "eqe_current_difference_mA_cm2": dict(zip(("perovskite", "silicon"), curr-PUBLISHED_EQE_CURRENT)),
        "comparison_tolerance_mA_cm2": CURRENT_TOLERANCE,
        "eqe_reference_check_passed": bool(np.all(abs(curr-PUBLISHED_EQE_CURRENT) <= CURRENT_TOLERANCE)),
        "quadrature_max_difference_mA_cm2": float(np.max(abs(curr-trap))),
        "reported_terminal_scan_pce_pct": 32.9,
        "exploratory_match": {
            "visible_to_near_ir_W_m2": matched,
            "common_photocurrent_mA_cm2": curr[0] + matched*delta[0],
            "current_margin_at_reference_mA_cm2": curr[0] - curr[1],
            "photocurrent_response_mA_cm2_per_W_m2": dict(zip(("perovskite", "silicon"), delta)),
        },
        "scope": "Measured curve audit and a fixed-EQE spectral response calculation.",
    }
    output.mkdir(exist_ok=False, parents=True)
    (output / "result.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    np.savetxt(output/"measured-jv.csv", np.column_stack((voltage, delivered)), delimiter=",",
               header="voltage_V,delivered_current_B_mA_cm2,delivered_current_C_mA_cm2", comments="")
    np.savetxt(output/"measured-eqe.csv", eqe_data, delimiter=",",
               header="wavelength_nm,perovskite_eqe,silicon_eqe,total_eqe", comments="")
    np.savetxt(output/"am15g-eqe-grid.csv", np.column_stack((wavelength, spectrum, eqe.T, direction)),
               delimiter=",", header="wavelength_nm,reference_W_m2_nm,perovskite_eqe,silicon_eqe,"
               "redistribution_per_W_m2_nm", comments="")
    np.savetxt(output/"spectral-redistribution.csv", np.column_stack((transfers, rows)), delimiter=",",
               header="visible_to_near_ir_W_m2,perovskite_mA_cm2,silicon_mA_cm2", comments="")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for raw numeric outputs")
    parser.add_argument("--inputs", type=Path, help="local directory with the two pinned source files")
    args = parser.parse_args()
    print(json.dumps(run(args.output, args.inputs), indent=2))

"""SCAPS-1D cross-validation path for candidates that meet the target in Solcore.

SCAPS-1D is a Windows program distributed by its authors on request and may not
be redistributed, so it is never run from here. This module

1. prepare - writes a job package: the device translated into SCAPS quantities
   (drift-diffusion parameters derived from the lumped Solcore model), absorption
   and spectrum files, and script templates;
2. ingest  - parses the two SCAPS .iv files with pyscaps, connects the subcells in
   series and compares the result with the Solcore record against the locked
   tolerances.

Reference to cite when SCAPS results are published: M. Burgelman, P. Nollet,
S. Degrave, Thin Solid Films 361-362, 527-532 (2000).
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel, Field

from .. import CLAIM_LABEL
from ..optics.nk import absorption_coefficient_per_cm
from ..optics.stack import build_screening_stack, solve_stack
from ..physics.constants import q, thermal_voltage
from ..physics.guards import guard_metrics
from ..physics.spectrum import _am15g_tables, am15g_power_W_m2
from ..records import CrossValidationRecord, Metrics, SimulationRecord
from .base import ToolContext, ToolOutcome

SIGMA_CM2 = 1e-15  # capture cross-section assumed for the single mid-gap defect
V_TH_CM_S = 1e7
SPECTRUM_STEP_NM = 2.0

# Generic, band-aligned, non-absorbing selective contacts: SM-1 does not model
# specific transport layers, so the SCAPS device must not introduce any either.
PEROVSKITE = {"chi_eV": 3.9, "epsilon": 22.0, "Nc_cm3": 2.2e18, "Nv_cm3": 2.2e18, "mu_n_cm2_Vs": 1.0, "mu_p_cm2_Vs": 1.0}
SILICON = {"Eg_eV": 1.12, "chi_eV": 4.05, "epsilon": 11.9, "Nc_cm3": 2.8e19, "Nv_cm3": 1.04e19,
           "mu_n_cm2_Vs": 1400.0, "mu_p_cm2_Vs": 450.0, "base_donor_cm3": 5e16}


class ScapsCrossValidationArgs(BaseModel):
    rationale: str = Field(description="One sentence: why this candidate is worth an independent drift-diffusion check.")
    action: Literal["prepare", "ingest"] = Field(
        description="prepare: write the SCAPS-1D job package for a promising candidate. ingest: parse SCAPS .iv results and compare."
    )
    record_id: str = Field(description="Simulation record id of the candidate, e.g. 'sim-0004'.")
    top_iv_file: str | None = Field(default=None, description="ingest: SCAPS .iv file of the top cell (default: <package>/results/<record>_top.iv).")
    bottom_iv_file: str | None = Field(default=None, description="ingest: SCAPS .iv file of the bottom cell (default: <package>/results/<record>_bottom.iv).")


# ----------------------------------------------------------------- parameter mapping

def intrinsic_density_sq(nc: float, nv: float, eg_eV: float, temperature_K: float) -> float:
    return nc * nv * np.exp(-eg_eV / thermal_voltage(temperature_K))


def scaps_parameters(record: SimulationRecord, model: dict) -> dict:
    """Drift-diffusion parameters that reproduce the lumped model's recombination.

    Top cell (intrinsic absorber, high injection at open circuit, n = p):
      K_rad = J01 / (q d ni^2)                    external radiative coefficient
      tau   = q d ni exp(Voc / 2Vt) / (2 J_nr)    equal SRH lifetimes, mid-gap defect
    Bottom cell (n-type wafer in low injection, bulk-limited):
      tau_p = q ni^2 W / (N_D J0)                 from the locked total saturation current
    with N_t = 1 / (sigma v_th tau).
    """
    temp = record.spec["temperature_K"]
    vt = thermal_voltage(temp)
    top, bottom = record.junctions
    q_C = q

    d_cm = record.spec["top_thickness_nm"] * 1e-7
    gap = record.spec["top_bandgap_eV"]
    ni2 = intrinsic_density_sq(PEROVSKITE["Nc_cm3"], PEROVSKITE["Nv_cm3"], gap, temp)
    j01 = top.j01_mA_cm2 * 1e-3  # A/cm2
    jph = top.photocurrent_mA_cm2 * 1e-3
    j_nr = (1.0 - top.ere) * jph
    carrier = np.sqrt(ni2) * np.exp(top.voc_standalone_V / (2.0 * vt))
    tau = q_C * d_cm * carrier / (2.0 * j_nr)
    top_cell = {
        "illumination": "through layer 1",
        "layers_front_to_back": [
            {"name": "electron_contact", "thickness_um": 0.02, "Eg_eV": 3.0, "chi_eV": PEROVSKITE["chi_eV"], "epsilon": 5.0,
             "Nc_cm3": 2.2e18, "Nv_cm3": 2.2e18, "mu_n_cm2_Vs": 1e-2, "mu_p_cm2_Vs": 1e-2, "ND_cm3": 1e18, "NA_cm3": 0.0,
             "absorption": "none", "defects": "none"},
            {"name": "perovskite", "thickness_um": record.spec["top_thickness_nm"] * 1e-3, "Eg_eV": gap, **PEROVSKITE,
             "ND_cm3": 1e12, "NA_cm3": 1e12, "K_rad_cm3_s": j01 / (q_C * d_cm * ni2),
             "absorption": "file top_absorber.abs",
             "defect": {"type": "neutral, single level at mid-gap", "Nt_cm3": 1.0 / (SIGMA_CM2 * V_TH_CM_S * tau),
                        "sigma_n_cm2": SIGMA_CM2, "sigma_p_cm2": SIGMA_CM2, "tau_n_equals_tau_p_s": tau}},
            {"name": "hole_contact", "thickness_um": 0.02, "Eg_eV": 3.0, "chi_eV": PEROVSKITE["chi_eV"] + gap - 3.0, "epsilon": 3.5,
             "Nc_cm3": 2.2e18, "Nv_cm3": 2.2e18, "mu_n_cm2_Vs": 1e-3, "mu_p_cm2_Vs": 1e-3, "ND_cm3": 0.0, "NA_cm3": 1e18,
             "absorption": "none", "defects": "none"},
        ],
        "contacts": "flat band at both contacts; no interface defects",
        "thermal_velocity_cm_s": V_TH_CM_S,
        "derived_from": {"J01_A_cm2": j01, "photocurrent_A_cm2": jph, "ERE": top.ere, "Voc_V": top.voc_standalone_V,
                         "ni_cm3": float(np.sqrt(ni2)), "carrier_density_at_Voc_cm3": float(carrier)},
    }

    w_cm = 200000 * 1e-7
    for layer in model["optics"]["stack_top_to_bottom"]:
        if layer["role"] == "bottom_absorber":
            w_cm = layer["thickness_nm"] * 1e-7
    ni2_si = intrinsic_density_sq(SILICON["Nc_cm3"], SILICON["Nv_cm3"], SILICON["Eg_eV"], temp)
    j0_total = (bottom.j01_mA_cm2 + bottom.j02_mA_cm2) * 1e-3
    tau_p = q_C * ni2_si * w_cm / (SILICON["base_donor_cm3"] * j0_total)
    bottom_cell = {
        "illumination": "through layer 1",
        "layers_front_to_back": [
            {"name": "p_emitter", "thickness_um": 0.05, **{k: v for k, v in SILICON.items() if k != "base_donor_cm3"},
             "ND_cm3": 0.0, "NA_cm3": 1e19, "absorption": "file bottom_absorber.abs", "defects": "none"},
            {"name": "n_base", "thickness_um": w_cm * 1e4, **{k: v for k, v in SILICON.items() if k != "base_donor_cm3"},
             "ND_cm3": SILICON["base_donor_cm3"], "NA_cm3": 0.0, "K_rad_cm3_s": 0.0, "auger": "off",
             "absorption": "file bottom_absorber.abs",
             "defect": {"type": "neutral, single level at mid-gap", "Nt_cm3": 1.0 / (SIGMA_CM2 * V_TH_CM_S * tau_p),
                        "sigma_n_cm2": SIGMA_CM2, "sigma_p_cm2": SIGMA_CM2, "tau_p_s": tau_p}},
        ],
        "contacts": "flat band; minority-carrier surface recombination velocity 1 cm/s, majority 1e7 cm/s at both contacts",
        "thermal_velocity_cm_s": V_TH_CM_S,
        "derived_from": {"J0_total_A_cm2": j0_total, "ni_cm3": float(np.sqrt(ni2_si)),
                         "note": "an effective bulk-limited wafer calibrated to the locked saturation current, not a model of a heterojunction cell"},
    }
    return {"temperature_K": temp, "top_cell": top_cell, "bottom_cell": bottom_cell,
            "external_series_resistance_ohm_cm2": model["electrical"]["series_resistance_ohm_cm2"]}


# -------------------------------------------------------------------------- package

def _spe_lines(wavelength_nm: np.ndarray, photon_fraction: np.ndarray) -> list[str]:
    """SCAPS spectrum rows: wavelength (nm) and power in that interval (W/m2)."""
    grid, _, power_per_nm = _am15g_tables()
    centres = np.arange(wavelength_nm[0], wavelength_nm[-1] + SPECTRUM_STEP_NM / 2, SPECTRUM_STEP_NM)
    fraction = np.interp(centres, wavelength_nm, photon_fraction)
    rows = []
    for centre, frac in zip(centres, fraction):
        cell = (grid >= centre - SPECTRUM_STEP_NM / 2) & (grid <= centre + SPECTRUM_STEP_NM / 2)
        rows.append(f"{centre:.1f}\t{frac * np.trapz(power_per_nm[cell], grid[cell]):.6e}")
    return rows


def equivalent_spectrum_fraction(absorbed: np.ndarray, alpha_per_cm: np.ndarray, thickness_cm: float) -> np.ndarray:
    """Fraction of AM1.5G to feed SCAPS so its single-pass Beer-Lambert absorption equals the TMM absorption."""
    single_pass = -np.expm1(-alpha_per_cm * thickness_cm)
    return np.where(single_pass > 1e-6, absorbed / np.maximum(single_pass, 1e-6), 0.0)


def _script(cell: dict, definition: str, spectrum: str, iv_name: str, v_stop: float, temperature: float) -> str:
    lines = [
        "// Template assembled from the SCAPS script commands documented in the SCAPS manual (ch. 10).",
        "// It was NOT executed against a SCAPS installation: check each property name against the",
        "// scriptdescription file of your SCAPS version before relying on it.",
        "set errorhandling.overwritefile",
        f"load definitionfile {definition}",
        f"load spectrumfile {spectrum}",
    ]
    for index, layer in enumerate(cell["layers_front_to_back"], start=1):
        p = f"layer{index}"
        lines += [
            f"// {layer['name']}",
            f"set {p}.thickness {layer['thickness_um']:.6g}",
            f"set {p}.Eg {layer['Eg_eV']:.4f}",
            f"set {p}.chi {layer['chi_eV']:.4f}",
            f"set {p}.epsilon {layer['epsilon']:.4g}",
            f"set {p}.NC {layer['Nc_cm3']:.4e}",
            f"set {p}.NV {layer['Nv_cm3']:.4e}",
            f"set {p}.mun {layer['mu_n_cm2_Vs']:.4e}",
            f"set {p}.mup {layer['mu_p_cm2_Vs']:.4e}",
            f"set {p}.ND {layer['ND_cm3']:.4e}",
            f"set {p}.NA {layer['NA_cm3']:.4e}",
        ]
        if "K_rad_cm3_s" in layer:
            lines.append(f"set {p}.radiative {layer['K_rad_cm3_s']:.4e}")
        if str(layer["absorption"]).startswith("file "):
            lines.append(f"set {p}.absorption.file {layer['absorption'][5:]}")
        if "defect" in layer:
            lines.append(f"set {p}.defect1.Ntotal {layer['defect']['Nt_cm3']:.4e}")
    lines += [
        f"action workingpoint.temperature {temperature:.2f}",
        "action light",
        "action iv.startV 0",
        f"action iv.stopV {v_stop:.2f}",
        "action iv.increment 0.005",
        "action iv.doiv",
        "clear simulations",
        "calculate singleshot",
        f"save results.iv {iv_name}",
    ]
    return "\n".join(lines) + "\n"


README = """# SCAPS-1D cross-validation package for {record_id}

{claim}

Solcore result to be checked (screening model {model_id}): PCE {pce:.2f} %, Voc {voc:.3f} V,
Jsc {jsc:.2f} mA/cm2, FF {ff:.1f} %.

Nothing in this folder was run through SCAPS. SCAPS-1D is obtained from its authors
(https://scaps.elis.ugent.be/) and must not be redistributed; cite M. Burgelman, P. Nollet,
S. Degrave, Thin Solid Films 361-362, 527-532 (2000) when you use its results.

## What to do

1. Build the two cells in SCAPS from `parameters.json` (three layers for the top cell, two for
   the bottom cell). Every number is in SCAPS script units (um, cm-3, cm2/Vs, eV).
   Transport layers do not absorb. Each absorber has one neutral mid-gap defect.
2. Copy `absorption/*.abs` into the SCAPS `absorption` folder and `spectrum/*.spe` into the
   SCAPS `spectrum` folder. Use `{record_id}_top.spe` for the top cell and `{record_id}_bottom.spe`
   for the bottom cell, with no extra filters and no contact reflection.
3. Simulate each cell at {temperature:.2f} K under illumination, I-V from 0 V past open circuit in
   5 mV steps, and save the I-V results as `results/{record_id}_top.iv` and
   `results/{record_id}_bottom.iv` in this folder.
4. Run `pvagent scaps-ingest --run <run directory> --record {record_id}`.

`scripts/*.script` are templates that set the same parameters on a saved baseline definition
with the right number of layers. They were assembled from the SCAPS manual and not executed.

## Why the spectra are not plain AM1.5G

SCAPS computes generation by single-pass Beer-Lambert absorption and has no thin-film
interference. Each `.spe` file is AM1.5G (ASTM G173-03) scaled, wavelength by wavelength,
so that single-pass absorption in the SCAPS absorber equals the absorption that the
transfer-matrix calculation found for that layer in the full stack. Both tools therefore
start from the same absorbed photon flux, and the comparison tests recombination and
transport, which is what a drift-diffusion solver adds to the lumped diode model.
The efficiency SCAPS prints refers to the scaled spectrum and is ignored; efficiency is
recomputed from the two J-V curves against the full AM1.5G power.

## How the tandem result is formed

The subcells are connected in series by adding their voltages at equal current, then the
lumped external series resistance of the screening model ({rs} ohm cm2) is applied. The
result must agree with Solcore within the locked tolerances and must itself reach the
target threshold to count as cross-validated.

## Known differences to expect

* The lumped model gives the top cell a non-radiative ideality of {n_top}; bulk
  Shockley-Read-Hall recombination in an intrinsic absorber behaves like ideality 2.
  SCAPS should therefore match the open-circuit voltage and return a lower fill factor.
* The silicon definition is an effective bulk-limited wafer calibrated to the locked
  saturation current, not a model of a heterojunction cell.
"""


def write_package(record: SimulationRecord, ctx: ToolContext) -> Path:
    model = ctx.locks.target["screening_model"]
    params = scaps_parameters(record, model)
    folder = ctx.artifact_dir(f"scaps/{record.record_id}")
    for sub in ("absorption", "spectrum", "scripts", "results"):
        (folder / sub).mkdir(exist_ok=True)

    layers, wl, _ = build_screening_stack(model["optics"], record.spec["top_bandgap_eV"], record.spec["top_thickness_nm"], record.spec["arc_thickness_nm"])
    stack = solve_stack(layers, wl)
    use = wl <= 1300.0
    by_role = {layer.role: layer for layer in layers}
    for role, name in (("top_absorber", "top"), ("bottom_absorber", "bottom")):
        layer = by_role[role]
        alpha = absorption_coefficient_per_cm(wl, layer.k)
        with (folder / "absorption" / f"{name}_absorber.abs").open("w") as handle:
            handle.write(f"/ absorption coefficient of the {name} absorber for {record.record_id}\n/lambda[nm]\talpha[m^-1]\n")
            for w, a in zip(wl[use], alpha[use]):
                handle.write(f"{w:.1f}\t{max(a * 100.0, 1e-3):.6e}\n")
        fraction = equivalent_spectrum_fraction(stack.absorbed[role], alpha, layer.thickness_nm * 1e-7)
        with (folder / "spectrum" / f"{record.record_id}_{name}.spe").open("w") as handle:
            handle.write(f"> AM1.5G (ASTM G173-03) scaled for the {name} absorber of {record.record_id}; see README.md\n>lambda (nm)\tP(W/m2)\n")
            handle.write("\n".join(_spe_lines(wl[use], fraction[use])) + "\n")

    top, bottom = record.junctions
    (folder / "scripts" / "top_cell.script").write_text(
        _script(params["top_cell"], "pvagent_top_baseline.def", f"{record.record_id}_top.spe", f"{record.record_id}_top.iv",
                top.voc_standalone_V + 0.1, params["temperature_K"]))
    (folder / "scripts" / "bottom_cell.script").write_text(
        _script(params["bottom_cell"], "pvagent_bottom_baseline.def", f"{record.record_id}_bottom.spe", f"{record.record_id}_bottom.iv",
                bottom.voc_standalone_V + 0.1, params["temperature_K"]))
    payload = {"record_id": record.record_id, "claim_label": CLAIM_LABEL, "solcore_metrics": record.metrics.model_dump(),
               "candidate": record.candidate, "spec": record.spec, **params}
    (folder / "parameters.json").write_text(json.dumps(payload, indent=2, default=float) + "\n")
    m = record.metrics
    (folder / "README.md").write_text(README.format(
        record_id=record.record_id, claim=CLAIM_LABEL, model_id=model["id"], pce=m.pce_percent, voc=m.voc_V, jsc=m.jsc_mA_cm2,
        ff=m.ff_percent, temperature=params["temperature_K"], rs=params["external_series_resistance_ohm_cm2"],
        n_top=model["electrical"]["top_subcell"]["nonradiative_ideality"]))
    return folder


# --------------------------------------------------------------------------- ingest

class ScapsParseError(RuntimeError):
    pass


def parse_scaps_iv(path: Path) -> dict:
    """Voltage (V) and photocurrent-positive current (mA/cm2) from a SCAPS .iv file, via pyscaps."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from pyscaps import iv as scaps_iv
    except ImportError as exc:
        raise ScapsParseError("pyscaps is not installed (pip install 'pvagent[scaps]')") from exc
    if not path.is_file():
        raise ScapsParseError(f"file not found: {path}")
    try:
        frame = scaps_iv.import_iv_data(str(path))
    except Exception as exc:  # pyscaps raises RuntimeError and assorted parsing errors
        raise ScapsParseError(f"pyscaps could not read {path.name}: {exc}") from exc
    column = next((c for c in frame.columns if c.strip().lower().startswith("jtot")), None)
    if column is None:
        raise ScapsParseError(f"{path.name}: no jtot column among {list(frame.columns)}")
    voltage = frame.index.to_numpy(dtype=float)
    current = frame[column].to_numpy(dtype=float)
    order = np.argsort(voltage)
    voltage, current = voltage[order], current[order]
    # SCAPS counts current entering the left contact as positive, so light current is usually negative.
    if current[np.argmin(np.abs(voltage))] < 0:
        current = -current
    reported = {}
    try:
        reported = {k: float(v) for k, v in scaps_iv.import_cell_parameters(str(path)).items()}
    except Exception:  # the summary block is optional
        pass
    return {"voltage_V": voltage, "current_mA_cm2": current, "reported": reported, "file": path.name}


def curve_metrics(voltage: np.ndarray, current: np.ndarray, power_in_mW_cm2: float) -> dict:
    """Voc, Jsc, FF, PCE of a sampled J-V curve (photocurrent positive)."""
    if voltage[0] > 1e-9 or current[0] <= 0:
        raise ScapsParseError("the sweep must start at 0 V with positive photocurrent")
    if current.min() > 0:
        raise ScapsParseError("the sweep ends before open circuit")
    crossing = int(np.argmax(current <= 0))
    v0, v1, j0, j1 = voltage[crossing - 1], voltage[crossing], current[crossing - 1], current[crossing]
    voc = v0 + (v1 - v0) * j0 / (j0 - j1)
    jsc = float(np.interp(0.0, voltage, current))
    fine = np.linspace(0.0, voc, 4001)
    power = fine * np.interp(fine, voltage, current)
    i = int(np.argmax(power))
    return {"pce_percent": 100.0 * power[i] / power_in_mW_cm2, "voc_V": float(voc), "jsc_mA_cm2": jsc,
            "ff_percent": 100.0 * power[i] / (voc * jsc), "vmpp_V": float(fine[i]),
            "jmpp_mA_cm2": float(power[i] / fine[i]) if fine[i] > 0 else 0.0, "pmpp_mW_cm2": float(power[i])}


def series_connect(curves: list[dict], r_series_ohm_cm2: float) -> tuple[np.ndarray, np.ndarray]:
    """Tandem J-V: subcell voltages added at equal current, minus the external resistive drop."""
    j_max = min(float(np.interp(0.0, c["voltage_V"], c["current_mA_cm2"])) for c in curves)
    j_min = max(float(c["current_mA_cm2"].min()) for c in curves)
    if j_min > 0:
        raise ScapsParseError("a subcell sweep ends before open circuit")
    # Only the power quadrant and a little beyond open circuit is needed; a sweep that runs far into
    # forward bias must not dilute the current grid.
    current = np.linspace(j_max, max(j_min, -0.05 * j_max), 6001)
    total = np.zeros_like(current)
    for curve in curves:
        j = curve["current_mA_cm2"]
        keep = np.concatenate([[True], np.diff(j) < 0])  # strictly decreasing part only
        total += np.interp(current, j[keep][::-1], curve["voltage_V"][keep][::-1])
    total -= current * 1e-3 * r_series_ohm_cm2
    order = np.argsort(total)
    voltage, current = total[order], current[order]
    start = np.interp(0.0, voltage, current)
    positive = voltage > 0
    return np.concatenate([[0.0], voltage[positive]]), np.concatenate([[start], current[positive]])


def compare(solcore: Metrics, scaps: dict, target: dict) -> tuple[dict, dict, bool]:
    tolerances = target["cross_validation"]["agreement_tolerances"]
    deltas, within = {}, {}
    for key in ("pce_percent", "voc_V", "jsc_mA_cm2", "ff_percent"):
        deltas[key] = scaps[key] - getattr(solcore, key)
        within[key] = abs(deltas[key]) <= tolerances[f"{key}_abs"]
    return deltas, within, scaps["pce_percent"] >= target["primary_criterion"]["threshold"]


def ingest(record: SimulationRecord, ctx: ToolContext, top_file: Path, bottom_file: Path, xval_id: str, package: Path) -> CrossValidationRecord:
    target = ctx.locks.target
    power_in = 0.1 * am15g_power_W_m2()
    notes: list[str] = []
    try:
        curves = [parse_scaps_iv(top_file), parse_scaps_iv(bottom_file)]
        for curve, junction in zip(curves, record.junctions):
            own = curve_metrics(curve["voltage_V"], curve["current_mA_cm2"], power_in)
            notes.append(f"{junction.name} cell in SCAPS: Voc {own['voc_V']:.3f} V, Jsc {own['jsc_mA_cm2']:.2f} mA/cm2 "
                         f"(Solcore subcell: {junction.voc_standalone_V:.3f} V, {junction.photocurrent_mA_cm2:.2f} mA/cm2)")
            reported = curve["reported"]
            if "Voc" in reported and abs(reported["Voc"] - own["voc_V"]) > 0.005:
                notes.append(f"{curve['file']}: SCAPS reports Voc {reported['Voc']:.4f} V but the curve gives {own['voc_V']:.4f} V")
        voltage, current = series_connect(curves, target["screening_model"]["electrical"]["series_resistance_ohm_cm2"])
        scaps = curve_metrics(voltage, current, power_in)
    except ScapsParseError as exc:
        return CrossValidationRecord(xval_id=xval_id, simulation_record_id=record.record_id, status="invalid",
                                     package_dir=str(package.relative_to(ctx.run_dir)), notes=[str(exc)])
    gaps = [j.bandgap_eV for j in record.junctions]
    failed = [g for g in guard_metrics(scaps, gaps, "tandem_2T", record.spec["temperature_K"]) if not g.passed]
    deltas, within, meets = compare(record.metrics, scaps, target)
    if failed:
        status = "invalid"
        notes += [f"SCAPS result is physically implausible: {g.name} ({g.detail})" for g in failed]
    else:
        status = "agrees" if all(within.values()) else "disagrees"
    return CrossValidationRecord(
        xval_id=xval_id, simulation_record_id=record.record_id, status=status,
        package_dir=str(package.relative_to(ctx.run_dir)), scaps_metrics=Metrics(**scaps),
        deltas=deltas, within_tolerance=within, meets_threshold=bool(meets), notes=notes,
    )


def scaps_cross_validation(args: ScapsCrossValidationArgs, ctx: ToolContext, xval_id: str) -> ToolOutcome:
    record = ctx.records.simulation_by_id(args.record_id)
    name = "scaps_cross_validation"
    if record is None:
        return ToolOutcome(tool=name, ok=False, error=f"no simulation record {args.record_id!r} in this campaign")
    target = ctx.locks.target
    threshold = target["primary_criterion"]["threshold"]
    if record.mode != "candidate" or record.fidelity != "tmm" or not record.plausible or record.metrics.pce_percent < threshold:
        return ToolOutcome(
            tool=name, ok=False,
            error=f"cross-validation is reserved for promising candidates: plausible candidate-mode tmm records at or above {threshold} %",
        )
    package = ctx.run_dir / "scaps" / record.record_id
    if args.action == "prepare":
        package = write_package(record, ctx)
        xval = CrossValidationRecord(xval_id=xval_id, simulation_record_id=record.record_id, status="prepared",
                                     package_dir=str(package.relative_to(ctx.run_dir)),
                                     notes=["package written; SCAPS-1D must be run outside this repository"])
        return ToolOutcome(tool=name, ok=True, cross_validation=xval, summary={
            "xval_id": xval_id, "status": "prepared", "package_dir": xval.package_dir,
            "expected_results": [f"results/{record.record_id}_top.iv", f"results/{record.record_id}_bottom.iv"],
            "note": "No SCAPS result exists yet. The candidate is NOT cross-validated until the .iv files are ingested and agree.",
        })
    if not package.is_dir():
        return ToolOutcome(tool=name, ok=False, error="no package for this record yet: run action='prepare' first")
    top_file = Path(args.top_iv_file) if args.top_iv_file else package / "results" / f"{record.record_id}_top.iv"
    bottom_file = Path(args.bottom_iv_file) if args.bottom_iv_file else package / "results" / f"{record.record_id}_bottom.iv"
    if not top_file.is_file() or not bottom_file.is_file():
        return ToolOutcome(tool=name, ok=False, error=(
            f"SCAPS result files not found ({top_file.name}, {bottom_file.name}). SCAPS-1D has not been run for this candidate; "
            "nothing can be ingested and no cross-validation result exists."))
    xval = ingest(record, ctx, top_file, bottom_file, xval_id, package)
    return ToolOutcome(tool=name, ok=xval.status != "invalid", cross_validation=xval,
                       error="; ".join(xval.notes) if xval.status == "invalid" else None,
                       summary={"xval_id": xval_id, "status": xval.status,
                                "scaps_metrics": xval.scaps_metrics.model_dump() if xval.scaps_metrics else None,
                                "solcore_metrics": record.metrics.model_dump(), "deltas_scaps_minus_solcore": xval.deltas,
                                "within_locked_tolerance": xval.within_tolerance, "scaps_meets_threshold": xval.meets_threshold,
                                "notes": xval.notes})

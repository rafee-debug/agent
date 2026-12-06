"""SCAPS-1D path: parameter mapping, package, pyscaps parsing, comparison.

No SCAPS output exists in this repository. The .iv files used here are written by
the test suite in SCAPS's file layout from an independent diode calculation, to
exercise parsing, series connection and the comparison rules.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from conftest import call, candidate, synthetic_subcell_curves, write_synthetic_scaps_iv
from pvagent.benchmark import evaluate_screening
from pvagent.physics.constants import q, thermal_voltage
from pvagent.tools.scaps import curve_metrics, equivalent_spectrum_fraction, parse_scaps_iv, scaps_parameters, series_connect

pytest.importorskip("pyscaps")


def _prepared(ctx):
    record = candidate(ctx).simulation
    out = call(ctx, "scaps_cross_validation", action="prepare", record_id=record.record_id)
    assert out.ok and out.cross_validation.status == "prepared"
    return record, ctx.run_dir / out.cross_validation.package_dir


def _write_results(package, record, **kwargs):
    for name, (voltage, current) in zip(("top", "bottom"), synthetic_subcell_curves(record, **kwargs)):
        write_synthetic_scaps_iv(package / "results" / f"{record.record_id}_{name}.iv", voltage, current)


def test_parameter_mapping_reproduces_the_lumped_recombination(ctx, locks):
    record = candidate(ctx).simulation
    params = scaps_parameters(record, locks.target["screening_model"])
    vt = thermal_voltage(298.15)
    top, top_j = params["top_cell"]["layers_front_to_back"][1], record.junctions[0]
    d_cm, ni = top["thickness_um"] * 1e-4, params["top_cell"]["derived_from"]["ni_cm3"]
    # radiative current of the SCAPS layer equals the reciprocity saturation current
    assert q * d_cm * top["K_rad_cm3_s"] * ni**2 == pytest.approx(top_j.j01_mA_cm2 * 1e-3, rel=1e-9)
    # SRH current at the lumped model's open-circuit voltage equals its non-radiative current
    n = ni * np.exp(top_j.voc_standalone_V / (2 * vt))
    tau = top["defect"]["tau_n_equals_tau_p_s"]
    assert q * d_cm * n / (2 * tau) == pytest.approx((1 - top_j.ere) * top_j.photocurrent_mA_cm2 * 1e-3, rel=1e-9)
    assert top["defect"]["Nt_cm3"] == pytest.approx(1 / (1e-15 * 1e7 * tau))
    assert 1e-8 < tau < 1e-5 and 1e-12 < top["K_rad_cm3_s"] < 1e-9  # physically ordinary values
    # hole contact valence band aligned with the absorber
    hole = params["top_cell"]["layers_front_to_back"][2]
    assert hole["chi_eV"] + hole["Eg_eV"] == pytest.approx(top["chi_eV"] + top["Eg_eV"])
    base = params["bottom_cell"]["layers_front_to_back"][1]
    ni_si = params["bottom_cell"]["derived_from"]["ni_cm3"]
    j0 = q * ni_si**2 * base["thickness_um"] * 1e-4 / (base["ND_cm3"] * base["defect"]["tau_p_s"])
    assert j0 == pytest.approx(1e-14, rel=1e-9)  # the locked 10 fA/cm2


def test_package_contents(ctx):
    record, package = _prepared(ctx)
    for name in ("README.md", "parameters.json", "absorption/top_absorber.abs", "absorption/bottom_absorber.abs",
                 f"spectrum/{record.record_id}_top.spe", f"spectrum/{record.record_id}_bottom.spe",
                 "scripts/top_cell.script", "scripts/bottom_cell.script"):
        assert (package / name).is_file(), name
    readme = (package / "README.md").read_text()
    assert "Not experimentally validated" in readme and "Nothing in this folder was run through SCAPS" in readme
    assert json.loads((package / "parameters.json").read_text())["solcore_metrics"]["pce_percent"] == record.metrics.pce_percent
    rows = [line.split("\t") for line in (package / "spectrum" / f"{record.record_id}_top.spe").read_text().splitlines() if not line.startswith(">")]
    top_power = sum(float(p) for _, p in rows)
    assert 300 < top_power < 700  # W/m2 of AM1.5G that the top absorber is offered
    script = (package / "scripts" / "top_cell.script").read_text()
    assert "NOT executed" in script and "set layer2.defect1.Ntotal" in script and script.strip().endswith(f"save results.iv {record.record_id}_top.iv")


def test_equivalent_spectrum_matches_absorbed_photons():
    alpha, d = np.array([1e5, 1e4, 1e2, 0.0]), 5e-5
    absorbed = np.array([0.80, 0.30, 0.004, 0.0])
    fraction = equivalent_spectrum_fraction(absorbed, alpha, d)
    assert fraction * -np.expm1(-alpha * d) == pytest.approx(absorbed)
    assert fraction[-1] == 0.0


def test_pyscaps_parses_the_scaps_layout(tmp_path):
    voltage = np.arange(0, 1.3, 0.005)
    current = 20.0 - 1e-17 * np.expm1(voltage / 0.02569)
    path = tmp_path / "cell.iv"
    write_synthetic_scaps_iv(path, voltage, current)
    curve = parse_scaps_iv(path)
    assert curve["current_mA_cm2"][0] == pytest.approx(20.0)  # sign flipped to photocurrent-positive
    assert curve["reported"]["Jsc"] == pytest.approx(20.0)
    metrics = curve_metrics(curve["voltage_V"], curve["current_mA_cm2"], 100.037)
    assert metrics["voc_V"] == pytest.approx(0.02569 * np.log(20.0 / 1e-17), abs=1e-3)
    assert 85 < metrics["ff_percent"] < 91


def test_ingest_agreeing_results_confirms_the_candidate(ctx, locks):
    record, package = _prepared(ctx)
    assert evaluate_screening(locks, ctx.records, {"G3"}).status == "MET_SOLCORE_ONLY"
    _write_results(package, record)
    out = call(ctx, "scaps_cross_validation", action="ingest", record_id=record.record_id)
    xval = out.cross_validation
    assert out.ok and xval.status == "agrees" and xval.meets_threshold
    assert abs(xval.deltas["pce_percent"]) < 0.1 and abs(xval.deltas["voc_V"]) < 0.005
    verdict = evaluate_screening(locks, ctx.records, {"G3"})
    assert verdict.status == "CROSS_VALIDATED" and verdict.stop


def test_ideality_two_keeps_voltage_and_costs_fill_factor(ctx, locks):
    """What bulk SRH recombination in a drift-diffusion solver is expected to do to this candidate."""
    record, package = _prepared(ctx)
    _write_results(package, record, top_ideality=2.0)
    xval = call(ctx, "scaps_cross_validation", action="ingest", record_id=record.record_id).cross_validation
    assert abs(xval.deltas["voc_V"]) < 0.005
    assert -5.0 < xval.deltas["ff_percent"] < -1.0 and xval.deltas["pce_percent"] < -0.3
    assert xval.status == "agrees"  # inside the locked tolerances...
    verdict = evaluate_screening(locks, ctx.records, {"G3"})
    # ...but confirmation also needs the SCAPS efficiency itself to reach the threshold
    assert verdict.status == ("CROSS_VALIDATED" if xval.meets_threshold else "CROSS_VALIDATION_FAILED")


def test_disagreeing_and_invalid_results_do_not_confirm(ctx, locks):
    record, package = _prepared(ctx)
    _write_results(package, record, voc_shift_V=-0.12)  # a top cell 120 mV worse than the lumped model
    xval = call(ctx, "scaps_cross_validation", action="ingest", record_id=record.record_id).cross_validation
    assert xval.status == "disagrees" and not xval.within_tolerance["voc_V"]
    assert evaluate_screening(locks, ctx.records, {"G3"}).status == "CROSS_VALIDATION_FAILED"
    # a sweep that stops before open circuit is rejected, not extrapolated
    voltage, current = synthetic_subcell_curves(record)[0]
    write_synthetic_scaps_iv(package / "results" / f"{record.record_id}_top.iv", voltage[:50], current[:50])
    bad = call(ctx, "scaps_cross_validation", action="ingest", record_id=record.record_id)
    assert not bad.ok and bad.cross_validation.status == "invalid" and "before open circuit" in bad.error


def test_cross_validation_is_reserved_for_promising_candidates_and_real_files(ctx):
    weak = candidate(ctx, gap=1.57, thickness=500.0, absorber="MAPbI3").simulation
    refused = call(ctx, "scaps_cross_validation", action="prepare", record_id=weak.record_id)
    assert not refused.ok and "reserved for promising candidates" in refused.error
    record, _ = _prepared(ctx)
    missing = call(ctx, "scaps_cross_validation", action="ingest", record_id=record.record_id)
    assert not missing.ok and "SCAPS-1D has not been run" in missing.error and missing.cross_validation is None


def test_series_connection_adds_voltages_at_equal_current():
    v = np.arange(0, 1.5, 0.005)
    top = {"voltage_V": v, "current_mA_cm2": 20.0 - 1e-20 * np.expm1(v / 0.02569)}
    bottom = {"voltage_V": v, "current_mA_cm2": 18.0 - 1e-11 * np.expm1(v / 0.02569)}
    voltage, current = series_connect([top, bottom], 0.0)
    metrics = curve_metrics(voltage, current, 100.037)
    assert metrics["jsc_mA_cm2"] == pytest.approx(18.0, abs=0.01)
    expected_voc = 0.02569 * (np.log(20.0 / 1e-20) + np.log(18.0 / 1e-11))
    assert metrics["voc_V"] == pytest.approx(expected_voc, abs=0.003)
    with_rs = curve_metrics(*series_connect([top, bottom], 5.0), 100.037)
    assert with_rs["ff_percent"] < metrics["ff_percent"] and with_rs["voc_V"] == pytest.approx(metrics["voc_V"], abs=0.003)

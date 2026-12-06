"""The Solcore engine: published limits, optics and the screening stack."""

from __future__ import annotations

import contextlib
import io

import numpy as np
import pytest

from pvagent.engine.solcore_engine import run_detailed_balance, run_tmm
from pvagent.optics.nk import load_nk, shifted_perovskite_nk, sources
from pvagent.optics.stack import OpticalLayer, build_screening_stack, solve_stack, wavelength_grid
from pvagent.physics.guards import evaluate_guards
from pvagent.physics.spectrum import am15g_power_W_m2


def test_engine_reproduces_every_published_case(locks):
    for case in locks.cases["cases"]:
        out = run_detailed_balance({"architecture": case["architecture"], **case["spec"]})
        tol = locks.tolerances(case)
        for name, published in case["published"].items():
            assert abs(out["metrics"][name] - published) <= tol[f"{name}_abs"], (case["id"], name, out["metrics"][name])
        assert abs(out["independent_check"]["pce_percent"] - out["metrics"]["pce_percent"]) < 1e-3
        assert all(g.passed for g in evaluate_guards(case["architecture"], out)), case["id"]


def test_solcore_native_detailed_balance_junction_agrees_for_two_sided_emission():
    """Solcore's own 'DB' junction (unit index, no reflection) radiates from both faces, like Ruhle's table."""
    from solcore.light_source import LightSource
    from solcore.solar_cell import SolarCell
    from solcore.solar_cell_solver import solar_cell_solver
    from solcore.structure import Junction

    wl = np.linspace(300, 4000, 3701) * 1e-9
    cell = SolarCell([Junction(kind="DB", T=298.15, Eg=1.34, A=1.0, R_shunt=np.inf, n=1.0)], T=298.15)
    with contextlib.redirect_stdout(io.StringIO()):
        solar_cell_solver(cell, "iv", user_options={
            "T_ambient": 298.15, "db_mode": "boltzmann", "voltages": np.linspace(0, 1.2, 2401), "internal_voltages": np.linspace(-1, 1.3, 9201),
            "light_iv": True, "wavelength": wl, "optics_method": "BL", "mpp": True,
            "light_source": LightSource(source_type="standard", version="AM1.5g", x=wl)})
    native = 100.0 * cell.iv["Pmpp"] / am15g_power_W_m2()
    ours = run_detailed_balance({"architecture": "single_junction", "bandgap_eV": 1.34, "temperature_K": 298.15, "emission": "both_sides"})
    assert native == pytest.approx(ours["metrics"]["pce_percent"], abs=0.15)
    assert ours["metrics"]["pce_percent"] == pytest.approx(33.16, abs=0.05)


def test_mismatched_tandem_current_equals_the_limiting_photocurrent():
    """Regression for Solcore's reverse-branch interpolation, which otherwise overstates Jsc."""
    out = run_detailed_balance({"architecture": "tandem_2T", "top_bandgap_eV": 1.55, "bottom_bandgap_eV": 1.12})
    limiting = min(j["photocurrent_mA_cm2"] for j in out["junctions"])
    assert out["metrics"]["jsc_mA_cm2"] == pytest.approx(limiting, rel=1e-6)


def test_bundled_optical_data_and_provenance():
    manifest = sources()
    assert manifest["refractiveindex_info_commit"]
    for name, meta in manifest["datasets"].items():
        table = load_nk(name)
        assert len(table.wavelength_nm) == meta["points"] and meta["license"] in ("CC0-1.0", "CC BY 4.0")
        assert np.all(np.diff(table.wavelength_nm) > 0) and np.all(table.k >= 0)


def test_bandgap_shift_moves_the_absorption_edge(locks):
    optics = locks.target["screening_model"]["optics"]
    wl = wavelength_grid(optics)
    kwargs = dict(dataset="Perovskite_Cs25Br20_Manzoor2018", base_gap_eV=1.68, anchor_alpha_per_cm=5000, urbach_energy_meV=15)
    edges = []
    for gap in (1.60, 1.68, 1.76):
        _, k, info = shifted_perovskite_nk(wl, gap, **kwargs)
        alpha = 4 * np.pi * k / (wl * 1e-7)
        edges.append(1239.84 / wl[np.argmax(alpha < 5000)])
        below = (1239.84 / wl) < info["urbach_anchor_eV"] - 0.02
        slope = np.polyfit((1239.84 / wl)[below][:40], np.log(alpha[below][:40]), 1)[0]
        assert 1.0 / slope == pytest.approx(0.015, rel=0.02)  # Urbach energy of the conditioned tail
    assert edges[0] < edges[1] < edges[2]
    assert edges[2] - edges[0] == pytest.approx(0.16, abs=0.02)


def test_shift_method_against_measured_wide_gap_data(locks):
    """Shifting the MAPbI3 data set to 1.68 eV should give a top-cell current close to the measured 1.68 eV film."""
    optics = locks.target["screening_model"]["optics"]
    layers, wl, _ = build_screening_stack(optics, 1.68, 500.0, 100.0)
    measured = solve_stack(layers, wl).budget_mA_cm2(1200.0)["absorbed_top_absorber"]
    n, k, _ = shifted_perovskite_nk(wl, 1.68, dataset="Perovskite_MAPbI3_Manzoor2018", base_gap_eV=1.56, anchor_alpha_per_cm=5000, urbach_energy_meV=15)
    swapped = [OpticalLayer(l.role, l.material, l.thickness_nm, n, k, l.coherent) if l.role == "top_absorber" else l for l in layers]
    shifted = solve_stack(swapped, wl).budget_mA_cm2(1200.0)["absorbed_top_absorber"]
    assert shifted == pytest.approx(measured, abs=1.0)


def test_screening_stack_conserves_energy_and_responds_physically(locks):
    model = locks.target["screening_model"]
    base = run_tmm({"top_bandgap_eV": 1.68, "top_thickness_nm": 400.0, "arc_thickness_nm": 100.0}, model)
    thick = run_tmm({"top_bandgap_eV": 1.68, "top_thickness_nm": 800.0, "arc_thickness_nm": 100.0}, model)
    wide = run_tmm({"top_bandgap_eV": 1.76, "top_thickness_nm": 400.0, "arc_thickness_nm": 100.0}, model)
    bare = run_tmm({"top_bandgap_eV": 1.68, "top_thickness_nm": 400.0, "arc_thickness_nm": 0.0}, model)
    top = lambda r: r["junctions"][0]["photocurrent_mA_cm2"]  # noqa: E731
    bottom = lambda r: r["junctions"][1]["photocurrent_mA_cm2"]  # noqa: E731
    assert base["optics"]["max_conservation_error"] < 1e-6
    assert top(thick) > top(base) and bottom(thick) < bottom(base)  # a thicker top cell takes light from silicon
    assert top(wide) < top(base) and bottom(wide) > bottom(base)  # a wider gap passes more light on
    assert wide["junctions"][0]["voc_standalone_V"] - base["junctions"][0]["voc_standalone_V"] == pytest.approx(0.08, abs=0.02)
    assert bare["optics"]["photon_current_budget_mA_cm2"]["reflected"] > base["optics"]["photon_current_budget_mA_cm2"]["reflected"]
    for result in (base, thick, wide, bare):
        assert all(g.passed for g in evaluate_guards("tandem_2T", result))


def test_locked_silicon_recombination_reproduces_the_record_cell_voltage(locks):
    """10 fA/cm2 must give 0.7475 V at 43.08 mA/cm2, and stay below silicon's intrinsic limit."""
    model = locks.target["screening_model"]
    out = run_tmm({"top_bandgap_eV": 1.68, "top_thickness_nm": 550.0, "arc_thickness_nm": 100.0}, model)
    silicon = out["junctions"][1]
    j0 = silicon["j01_mA_cm2"] + silicon["j02_mA_cm2"]
    assert j0 == pytest.approx(1e-11, rel=1e-9)  # 10 fA/cm2 in mA/cm2
    assert 0.0256926 * np.log(43.08 / j0) == pytest.approx(0.7475, abs=0.0005)
    assert silicon["ere"] < 0.01  # the planar radiative share is far below the 1 % of a textured record cell
    # an ERE of 1 % on this planar stack is the inconsistency that lock revision 2 removed
    bad = run_tmm({"top_bandgap_eV": 1.68, "top_thickness_nm": 550.0, "arc_thickness_nm": 100.0, "ere_bottom": 0.01}, model)
    assert "silicon_voltage_within_intrinsic_limit" in {g.name for g in evaluate_guards("tandem_2T", bad) if not g.passed}

"""Locked files, the independent physics module, guards and composition handling."""

from __future__ import annotations

import json
import shutil

import numpy as np
import pytest

from pvagent.locks import EXPECTED_SHA256, LockError, TARGET_FILE, sha256_file, verify_locks
from pvagent.paths import repo_root
from pvagent.physics import detailed_balance as db
from pvagent.physics.constants import thermal_voltage
from pvagent.physics.guards import evaluate_guards
from pvagent.physics.perovskite import (
    CompositionError, elements_of, empirical_bandgap, hill_formula, parse_composition, reduced_integer_formula, site_fractions,
)
from pvagent.physics.spectrum import am15g_power_W_m2


def test_locked_files_match_their_hashes(locks):
    assert verify_locks()[TARGET_FILE] == EXPECTED_SHA256[TARGET_FILE]
    history = json.loads((repo_root() / "benchmarks" / "lock_history.json").read_text())
    assert history[TARGET_FILE][-1]["sha256"] == locks.target_sha256
    assert locks.target["primary_criterion"] == {"metric": "pce_percent", "operator": ">=", "threshold": 30.0}


def test_edited_target_is_detected(tmp_path):
    root = repo_root()
    for name in ("TARGET.lock.json", "benchmarks/published_cases.json", "benchmarks/LOCKS.sha256"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / name, tmp_path / name)
    verify_locks(tmp_path)
    target = tmp_path / "TARGET.lock.json"
    target.write_text(target.read_text().replace('"threshold": 30.0', '"threshold": 25.0'))
    with pytest.raises(LockError):
        verify_locks(tmp_path)
    # updating the hash file alone is not enough: the hash fixed in the code still disagrees
    (tmp_path / "benchmarks/LOCKS.sha256").write_text(
        f"{sha256_file(target)}  TARGET.lock.json\n{sha256_file(tmp_path / 'benchmarks/published_cases.json')}  benchmarks/published_cases.json\n")
    with pytest.raises(LockError):
        verify_locks(tmp_path)


def test_am15g_power_is_one_sun():
    assert am15g_power_W_m2() == pytest.approx(1000.37, abs=0.05)


def test_independent_physics_reproduces_published_single_junction_cases(locks):
    for case in locks.cases["cases"]:
        if case["architecture"] != "single_junction":
            continue
        spec, tol = case["spec"], locks.tolerances(case)
        out = db.sq_limit(spec["bandgap_eV"], spec["temperature_K"], 1.0 if spec["emission"] == "front_only" else 2.0)
        got = {"pce_percent": out["pce_percent"], "jsc_mA_cm2": 0.1 * out["jsc"], "voc_V": out["voc"], "ff_percent": 100 * out["ff"]}
        for name, published in case["published"].items():
            assert abs(got[name] - published) <= tol[f"{name}_abs"], (case["id"], name)


def test_independent_physics_reproduces_published_tandem_limit(locks):
    spec = locks.case("futscher2016_2T_1.73eV")["spec"]
    out = db.tandem_2t_limit(spec["top_bandgap_eV"], spec["bottom_bandgap_eV"], spec["temperature_K"])
    assert out["pce_percent"] == pytest.approx(45.1, abs=0.15)
    # the published optimum: neighbouring gaps are worse
    assert out["pce_percent"] > db.tandem_2t_limit(1.68, 1.12)["pce_percent"]
    assert out["pce_percent"] > db.tandem_2t_limit(1.78, 1.12)["pce_percent"]


def test_emission_from_both_faces_costs_kt_ln2():
    one, two = db.sq_limit(1.34, 298.15, 1.0), db.sq_limit(1.34, 298.15, 2.0)
    assert one["voc"] - two["voc"] == pytest.approx(thermal_voltage(298.15) * np.log(2.0), abs=1e-5)


def test_ere_sets_the_voltage_loss():
    vt = thermal_voltage(298.15)
    jph, j01 = 200.0, 1e-20
    for ideality in (1.0, 1.5, 2.0):
        j02, voc = db.nonradiative_j02(jph, j01, 0.01, ideality, vt)
        assert voc == pytest.approx(vt * np.log(jph / j01) - vt * np.log(100.0), abs=1e-6)
        assert db.DiodeJunction(jph, j01, j02, ideality).voc(vt) == pytest.approx(voc, abs=1e-5)


def test_series_connection_is_limited_by_the_smaller_current():
    vt = thermal_voltage(298.15)
    out = db.series_connected([db.DiodeJunction(220.0, 1e-22), db.DiodeJunction(180.0, 1e-13)], vt)
    assert out["jsc"] == pytest.approx(180.0, rel=1e-6)


def _result(**metrics):
    base = {"pce_percent": 20.0, "voc_V": 0.70, "jsc_mA_cm2": 35.0, "ff_percent": 81.6, "vmpp_V": 0.6, "jmpp_mA_cm2": 33.3, "pmpp_mW_cm2": 20.0}
    base.update(metrics)
    junction = {"name": "junction", "bandgap_eV": 1.12, "photocurrent_mA_cm2": 35.0, "j01_mA_cm2": 6e-14, "j02_mA_cm2": 0.0,
                "nonradiative_ideality": 1.0, "ere": 1.0, "voc_radiative_V": 0.872, "voc_standalone_V": base["voc_V"]}
    return {"metrics": base, "junctions": [junction], "independent_check": {"pce_percent": base["pce_percent"]},
            "temperature_K": 298.15, "mpp_on_grid_edge": False}


def test_guards_pass_a_sane_result_and_flag_impossible_ones():
    assert all(g.passed for g in evaluate_guards("single_junction", _result()))
    failed = lambda r: {g.name for g in evaluate_guards("single_junction", r) if not g.passed}  # noqa: E731
    assert "voc_below_bandgap_junction" in failed(_result(voc_V=1.2))
    assert "voc_not_above_radiative_limit_junction" in failed(_result(voc_V=0.90))
    assert "jsc_not_above_limiting_photocurrent" in failed(_result(jsc_mA_cm2=40.0))
    assert "fill_factor_not_above_ideal_diode" in failed(_result(ff_percent=95.0))
    assert "pce_not_above_detailed_balance_limit" in failed(_result(pce_percent=34.0))
    assert "finite_positive_metrics" in failed(_result(pce_percent=float("nan")))


def test_composition_parsing():
    amounts = parse_composition("Cs0.05(FA0.77MA0.23)0.95Pb(I0.77Br0.23)3")
    assert amounts["FA"] == pytest.approx(0.7315) and amounts["Br"] == pytest.approx(0.69)
    sites = site_fractions("Cs0.25FA0.75Pb(I0.8Br0.2)3")
    assert sites["A"] == pytest.approx({"Cs": 0.25, "FA": 0.75}) and sites["X"]["Br"] == pytest.approx(0.2)
    assert elements_of("MAPbI3") == {"C", "H", "N", "Pb", "I"}
    assert hill_formula(reduced_integer_formula("CsPbI3")) == "CsI3Pb"
    assert hill_formula(reduced_integer_formula("MAPbI3")) == "CH6I3NPb"
    assert reduced_integer_formula("Cs0.25FA0.75Pb(I0.8Br0.2)3") is None
    with pytest.raises(CompositionError):
        parse_composition("Cs(PbI3")


def test_published_bandgap_relations():
    assert empirical_bandgap("MAPbI3")["bandgap_eV"] == pytest.approx(1.57)
    assert empirical_bandgap("MAPbBr3")["bandgap_eV"] == pytest.approx(2.29)
    assert empirical_bandgap("CsPbI2Br")["bandgap_eV"] == pytest.approx(1.91, abs=0.005)
    bush = empirical_bandgap("Cs0.17FA0.83Pb(I0.75Br0.25)3")
    assert bush["bandgap_eV"] == pytest.approx(1.68, abs=1e-6) and bush["in_validity_range"]
    assert empirical_bandgap("Cs0.05(FA0.77MA0.23)0.95Pb(I0.77Br0.23)3") is None  # no verified relation for triple cations
    assert empirical_bandgap("FASnI3") is None

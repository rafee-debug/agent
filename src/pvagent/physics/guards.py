"""Deterministic plausibility guards.

A simulation record counts toward a benchmark only if every guard passes. Each
guard is a bound from device physics that no correct simulation can violate.
"""

from __future__ import annotations

import math

from ..records import Guard
from . import detailed_balance as db
from .constants import thermal_voltage
from .spectrum import am15g_power_W_m2

PCE_SLACK = 0.05  # % abs, numerical
CROSS_CHECK_TOL = 0.02  # % abs between Solcore and the independent solver
# Intrinsic (Auger + radiative) limit of crystalline silicon: Voc 757 mV at 43.4 mA/cm2 (Niewelt et al. 2022).
SILICON_INTRINSIC_VOC_V = 0.757
SILICON_REFERENCE_JSC_A_M2 = 434.0


def evaluate_guards(architecture: str, result: dict) -> list[Guard]:
    metrics, junctions = result["metrics"], result["junctions"]
    temp = result["temperature_K"]
    vt = thermal_voltage(temp)
    guards: list[Guard] = []

    def add(name: str, passed: bool, detail: str) -> None:
        guards.append(Guard(name=name, passed=bool(passed), detail=detail))

    numbers = [v for v in metrics.values() if v is not None]
    add("finite_positive_metrics", all(math.isfinite(v) and v > 0 for v in numbers), "all reported metrics are finite and positive")

    add(
        "maximum_power_point_resolved",
        not result.get("mpp_on_grid_edge", False),
        "the maximum power point lies inside the simulated voltage range",
    )

    delta = abs(result["independent_check"]["pce_percent"] - metrics["pce_percent"])
    add(
        "independent_solver_agrees",
        delta <= CROSS_CHECK_TOL,
        f"Solcore and the independent diode solver differ by {delta:.4f} % abs (limit {CROSS_CHECK_TOL})",
    )

    for j in junctions:
        if j["bandgap_eV"] is not None:
            add(
                f"voc_below_bandgap_{j['name']}",
                j["voc_standalone_V"] < j["bandgap_eV"],
                f"{j['name']}: Voc {j['voc_standalone_V']:.3f} V vs Eg/q {j['bandgap_eV']:.3f} V",
            )
        add(
            f"voc_not_above_radiative_limit_{j['name']}",
            j["voc_standalone_V"] <= j["voc_radiative_V"] + 1e-6,
            f"{j['name']}: Voc {j['voc_standalone_V']:.4f} V vs radiative limit {j['voc_radiative_V']:.4f} V",
        )

    if architecture != "tandem_4T":
        voc_limit = sum(j["voc_radiative_V"] for j in junctions)
        add(
            "device_voc_not_above_radiative_limit",
            metrics["voc_V"] <= voc_limit + 1e-3,
            f"Voc {metrics['voc_V']:.4f} V vs sum of radiative limits {voc_limit:.4f} V",
        )
        jsc_limit = min(j["photocurrent_mA_cm2"] for j in junctions)
        add(
            "jsc_not_above_limiting_photocurrent",
            metrics["jsc_mA_cm2"] <= jsc_limit * (1 + 1e-4) + 1e-6,
            f"Jsc {metrics['jsc_mA_cm2']:.3f} vs smallest subcell photocurrent {jsc_limit:.3f} mA/cm2",
        )
        ff_limit = 100.0 * db.ideal_fill_factor(metrics["voc_V"], vt)
        add(
            "fill_factor_not_above_ideal_diode",
            metrics["ff_percent"] <= ff_limit + 0.05,
            f"FF {metrics['ff_percent']:.2f} % vs ideal-diode bound {ff_limit:.2f} % at this Voc",
        )

    optics = result.get("optics")
    if optics:
        incident = optics["incident_photon_current_full_grid_mA_cm2"]
        collected = sum(j["photocurrent_mA_cm2"] for j in junctions)
        add(
            "photocurrent_within_incident_photons",
            collected <= incident + 1e-6,
            f"sum of subcell photocurrents {collected:.2f} vs incident photon current {incident:.2f} mA/cm2",
        )
        err = optics["max_conservation_error"]
        add("optical_energy_conserved", err <= 2e-3, f"max |R + A + T - 1| = {err:.2e}")

    for j in junctions:
        if j.get("material") == "crystalline silicon":
            # One-sun voltage this junction's recombination would allow, against the Auger limit.
            diode = db.DiodeJunction(SILICON_REFERENCE_JSC_A_M2, 10.0 * j["j01_mA_cm2"], 10.0 * j["j02_mA_cm2"], j["nonradiative_ideality"])
            implied = diode.voc(vt)
            add(
                "silicon_voltage_within_intrinsic_limit",
                implied <= SILICON_INTRINSIC_VOC_V + 5e-4,
                f"silicon recombination implies a one-sun Voc of {implied:.3f} V; intrinsic limit {SILICON_INTRINSIC_VOC_V} V (Niewelt 2022)",
            )

    gaps = [j["bandgap_eV"] for j in junctions]
    if all(g is not None for g in gaps):
        if architecture == "single_junction":
            limit = db.sq_limit(gaps[0], temp)["pce_percent"]
            label = "single-junction Shockley-Queisser limit"
        elif architecture == "tandem_2T":
            limit = db.tandem_2t_upper_bound_percent(gaps[0], gaps[1], temp)
            label = "two-terminal detailed-balance limit for these gaps"
        else:
            vt_ = vt
            top = db.ideal_diode_point(db.step_photocurrent_A_m2(gaps[0]), db.step_j0_A_m2(gaps[0], temp), vt_)
            bot = db.ideal_diode_point(db.step_photocurrent_A_m2(gaps[1], gaps[0]), db.step_j0_A_m2(gaps[1], temp), vt_)
            limit = 100.0 * (top["pmpp"] + bot["pmpp"]) / am15g_power_W_m2()
            label = "four-terminal detailed-balance limit for these gaps"
        add(
            "pce_not_above_detailed_balance_limit",
            metrics["pce_percent"] <= limit + PCE_SLACK,
            f"PCE {metrics['pce_percent']:.2f} % vs {label} {limit:.2f} %",
        )
    return guards


def guard_metrics(metrics: dict, bandgaps_eV: list[float], architecture: str = "tandem_2T", temperature_K: float = 298.15) -> list[Guard]:
    """Bounds that need only headline numbers; used for results from other tools (SCAPS)."""
    vt = thermal_voltage(temperature_K)
    guards: list[Guard] = []
    voc_bound = sum(bandgaps_eV)
    guards.append(Guard(name="voc_below_sum_of_bandgaps", passed=metrics["voc_V"] < voc_bound,
                        detail=f"Voc {metrics['voc_V']:.3f} V vs {voc_bound:.3f} V"))
    ff_limit = 100.0 * db.ideal_fill_factor(metrics["voc_V"], vt)
    guards.append(Guard(name="fill_factor_not_above_ideal_diode", passed=metrics["ff_percent"] <= ff_limit + 0.05,
                        detail=f"FF {metrics['ff_percent']:.2f} % vs {ff_limit:.2f} %"))
    if architecture == "single_junction":
        jsc_bound = 0.1 * db.step_photocurrent_A_m2(bandgaps_eV[0])
        limit = db.sq_limit(bandgaps_eV[0], temperature_K)["pce_percent"]
    else:
        jsc_bound = 0.1 * db.step_photocurrent_A_m2(min(bandgaps_eV)) / 1.0
        limit = db.tandem_2t_upper_bound_percent(max(bandgaps_eV), min(bandgaps_eV), temperature_K)
    guards.append(Guard(name="jsc_within_available_photons", passed=metrics["jsc_mA_cm2"] <= jsc_bound * 1.005,
                        detail=f"Jsc {metrics['jsc_mA_cm2']:.2f} vs photon limit {jsc_bound:.2f} mA/cm2"))
    guards.append(Guard(name="pce_not_above_detailed_balance_limit", passed=metrics["pce_percent"] <= limit + PCE_SLACK,
                        detail=f"PCE {metrics['pce_percent']:.2f} % vs limit {limit:.2f} %"))
    return guards

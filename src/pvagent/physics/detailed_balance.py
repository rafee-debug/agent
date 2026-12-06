"""Independent detailed-balance and diode algebra.

Nothing here calls Solcore. The plausibility guards use it to bound what the
engine may report, and the tests use it to cross-check the engine.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import lambertw

from .constants import HC_EV_NM, thermal_voltage
from .spectrum import (
    am15g_grid_nm,
    am15g_photon_flux,
    am15g_power_W_m2,
    radiative_saturation_current_A_m2,
)
from .constants import q


def step_photocurrent_A_m2(e_low_eV: float, e_high_eV: float | None = None, absorptance: float = 1.0) -> float:
    """Photocurrent of a step absorber for photon energies in [e_low, e_high]."""
    lam_hi = HC_EV_NM / e_low_eV
    lam_lo = HC_EV_NM / e_high_eV if e_high_eV else am15g_grid_nm()[0]
    grid = am15g_grid_nm()
    nodes = np.concatenate([[lam_lo], grid[(grid > lam_lo) & (grid < lam_hi)], [lam_hi]])
    return float(absorptance * q * np.trapz(am15g_photon_flux(nodes), nodes))


def step_j0_A_m2(bandgap_eV: float, temperature_K: float, hemispheres: float = 1.0, emissivity: float = 1.0) -> float:
    """Radiative saturation current of a step emitter."""
    kT_eV = thermal_voltage(temperature_K)
    energy = np.linspace(bandgap_eV, bandgap_eV + 50.0 * kT_eV, 5001)
    return radiative_saturation_current_A_m2(energy, np.full_like(energy, emissivity), temperature_K, hemispheres)


def ideal_diode_point(jph: float, j0: float, vt: float) -> dict:
    """Voc and maximum power point of J = jph - j0 (exp(V/vt) - 1), exactly."""
    voc = vt * np.log(jph / j0 + 1.0)
    vmpp = vt * (lambertw(np.e * (jph / j0 + 1.0)).real - 1.0)
    jmpp = jph - j0 * np.expm1(vmpp / vt)
    return {"voc": voc, "vmpp": vmpp, "jmpp": jmpp, "pmpp": vmpp * jmpp, "ff": vmpp * jmpp / (voc * jph)}


def ideal_fill_factor(voc_V: float, vt: float) -> float:
    """Fill factor of one ideal diode (ideality 1, no resistance) with this Voc."""
    ratio = np.expm1(voc_V / vt)  # jph / j0
    return float(ideal_diode_point(ratio, 1.0, vt)["ff"])


@dataclass(frozen=True)
class DiodeJunction:
    """Two-diode junction, currents in A/m2."""

    jph: float
    j01: float
    j02: float = 0.0
    n2: float = 2.0

    def output_current(self, voltage: np.ndarray, vt: float) -> np.ndarray:
        return self.jph - self.j01 * np.expm1(voltage / vt) - self.j02 * np.expm1(voltage / (self.n2 * vt))

    def voc(self, vt: float) -> float:
        hi = vt * np.log(self.jph / self.j01 + 1.0)
        grid = np.linspace(0.0, hi, 20001)
        return float(np.interp(0.0, -self.output_current(grid, vt), grid))

    def voltage_at(self, current: np.ndarray, vt: float) -> np.ndarray:
        """Junction voltage delivering each output current (< jph)."""
        hi = vt * np.log(self.jph / self.j01 + 1.0) + 2.0 * vt
        grid = np.linspace(-0.2, hi, 40001)
        out = self.output_current(grid, vt)
        return np.interp(current, out[::-1], grid[::-1])


def series_connected(junctions: list[DiodeJunction], vt: float, r_series_ohm_m2: float = 0.0) -> dict:
    """Voc, Jsc and maximum power of junctions in series (independent solver)."""
    j_limit = min(j.jph for j in junctions)

    def total_voltage(current):
        current = np.atleast_1d(current)
        return sum(j.voltage_at(current, vt) for j in junctions) - current * r_series_ohm_m2

    voc = float(total_voltage(0.0)[0])
    grid = np.linspace(0.0, j_limit, 20001)
    volts = total_voltage(grid)
    jsc = float(np.interp(0.0, -volts, grid)) if volts[-1] < 0 else float(j_limit)
    res = minimize_scalar(
        lambda j: -j * total_voltage(j)[0], bounds=(0.0, j_limit * (1 - 1e-9)), method="bounded",
        options={"xatol": j_limit * 1e-9},
    )
    jmpp = float(res.x)
    vmpp = float(total_voltage(jmpp)[0])
    pmpp = jmpp * vmpp
    return {"voc": voc, "jsc": jsc, "vmpp": vmpp, "jmpp": jmpp, "pmpp": pmpp, "ff": pmpp / (voc * jsc)}


def nonradiative_j02(jph: float, j01: float, ere: float, n2: float, vt: float) -> tuple[float, float]:
    """(j02, Voc) such that the radiative share of recombination is `ere` at open circuit.

    At open circuit the recombination current equals jph; a fraction `ere`
    flows through the radiative (ideality 1) diode.
    """
    if not 0.0 < ere <= 1.0:
        raise ValueError("ERE must be in (0, 1]")
    voc = vt * np.log(ere * jph / j01 + 1.0)
    if ere >= 1.0:
        return 0.0, float(voc)
    return float((1.0 - ere) * jph / np.expm1(voc / (n2 * vt))), float(voc)


def sq_limit(bandgap_eV: float, temperature_K: float = 298.15, hemispheres: float = 1.0) -> dict:
    """Shockley-Queisser limit of a step absorber under AM1.5G."""
    vt = thermal_voltage(temperature_K)
    jph = step_photocurrent_A_m2(bandgap_eV)
    point = ideal_diode_point(jph, step_j0_A_m2(bandgap_eV, temperature_K, hemispheres), vt)
    return {**point, "jsc": jph, "pce_percent": 100.0 * point["pmpp"] / am15g_power_W_m2()}


def tandem_2t_limit(
    top_eV: float,
    bottom_eV: float,
    temperature_K: float = 298.15,
    top_absorptance: float = 1.0,
    top_emissivity: float | None = None,
    hemispheres: float = 1.0,
) -> dict:
    """Radiative limit of a series-connected two-junction stack of step absorbers."""
    vt = thermal_voltage(temperature_K)
    emissivity = top_absorptance if top_emissivity is None else top_emissivity
    full_top = step_photocurrent_A_m2(top_eV)
    top = DiodeJunction(top_absorptance * full_top, step_j0_A_m2(top_eV, temperature_K, hemispheres, emissivity))
    bottom = DiodeJunction(
        step_photocurrent_A_m2(bottom_eV, top_eV) + (1.0 - top_absorptance) * full_top,
        step_j0_A_m2(bottom_eV, temperature_K, hemispheres),
    )
    out = series_connected([top, bottom], vt)
    return {**out, "pce_percent": 100.0 * out["pmpp"] / am15g_power_W_m2()}


def tandem_2t_upper_bound_percent(top_eV: float, bottom_eV: float, temperature_K: float = 298.15) -> float:
    """Best radiative 2T efficiency for these gaps over any top-cell transparency."""
    res = minimize_scalar(
        lambda a: -tandem_2t_limit(top_eV, bottom_eV, temperature_K, top_absorptance=a, top_emissivity=a)["pce_percent"],
        bounds=(0.3, 1.0), method="bounded", options={"xatol": 1e-4},
    )
    opaque = tandem_2t_limit(top_eV, bottom_eV, temperature_K)["pce_percent"]
    return float(max(-res.fun, opaque))

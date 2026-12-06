"""Solar and thermal photon fluxes.

The AM1.5G table is the ASTM G173-03 global-tilt spectrum shipped with Solcore;
input power is its own integral, so energy accounting is self-consistent.
"""

from __future__ import annotations

import warnings
from functools import lru_cache

import numpy as np

from .constants import HC_EV_NM, c, h, k_B, q

# 0.5 nm divides every step of the ASTM table (0.5, 1 and 5 nm), so linear
# interpolation onto this grid reproduces the tabulated spectrum exactly.
_GRID_NM = np.arange(280.0, 4000.0 + 0.25, 0.5)


@lru_cache(maxsize=1)
def _am15g_tables() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from solcore.light_source import LightSource

        wl_m = _GRID_NM * 1e-9
        _, photons = LightSource(
            source_type="standard", version="AM1.5g", x=wl_m, output_units="photon_flux_per_m"
        ).spectrum()
        _, power = LightSource(
            source_type="standard", version="AM1.5g", x=wl_m, output_units="power_density_per_m"
        ).spectrum()
    # per nm
    return _GRID_NM.copy(), np.asarray(photons) * 1e-9, np.asarray(power) * 1e-9


def am15g_photon_flux(wavelength_nm: np.ndarray) -> np.ndarray:
    """Photon flux density in photons / (m2 s nm); zero outside 280-4000 nm."""
    grid, photons, _ = _am15g_tables()
    return np.interp(wavelength_nm, grid, photons, left=0.0, right=0.0)


def am15g_grid_nm() -> np.ndarray:
    return _am15g_tables()[0]


@lru_cache(maxsize=1)
def am15g_power_W_m2() -> float:
    grid, _, power = _am15g_tables()
    return float(np.trapz(power, grid))


def blackbody_photon_flux(energy_eV: np.ndarray, temperature_K: float, hemispheres: float = 1.0) -> np.ndarray:
    """Thermal photon flux emitted by a black surface, photons / (m2 s eV).

    `hemispheres` = 1 for emission through the front only (perfect rear mirror),
    2 for a slab radiating from both faces.
    """
    energy_J = np.asarray(energy_eV, dtype=float) * q
    occupation = 1.0 / np.expm1(energy_J / (k_B * temperature_K))
    per_joule = 2.0 * np.pi / (h**3 * c**2) * energy_J**2 * occupation
    return hemispheres * per_joule * q


def photocurrent_A_m2(wavelength_nm: np.ndarray, eqe: np.ndarray) -> float:
    """q * integral(EQE * AM1.5G photon flux), on the union of both grids."""
    wavelength_nm = np.asarray(wavelength_nm, dtype=float)
    lo, hi = wavelength_nm[0], wavelength_nm[-1]
    grid = am15g_grid_nm()
    nodes = np.union1d(wavelength_nm, grid[(grid >= lo) & (grid <= hi)])
    values = np.interp(nodes, wavelength_nm, eqe) * am15g_photon_flux(nodes)
    return float(q * np.trapz(values, nodes))


def radiative_saturation_current_A_m2(
    energy_eV: np.ndarray, emissivity: np.ndarray, temperature_K: float, hemispheres: float = 1.0
) -> float:
    """q * integral(emissivity * blackbody photon flux) over photon energy."""
    flux = blackbody_photon_flux(energy_eV, temperature_K, hemispheres)
    return float(q * np.trapz(np.asarray(emissivity) * flux, energy_eV))


def step_band_edge_nm(bandgap_eV: float) -> float:
    return HC_EV_NM / bandgap_eV

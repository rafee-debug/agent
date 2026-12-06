"""Bundled optical constants: loading, band-gap shifting and sub-gap conditioning."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from ..paths import DATA_DIR
from ..physics.constants import HC_EV_NM

NK_DIR = DATA_DIR / "nk"


@dataclass(frozen=True)
class NKTable:
    name: str
    wavelength_nm: np.ndarray
    n: np.ndarray
    k: np.ndarray

    def at(self, wavelength_nm: np.ndarray, log_k: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """n and k on a new grid; values are held constant beyond the tabulated range."""
        wl = np.asarray(wavelength_nm, dtype=float)
        n = np.interp(wl, self.wavelength_nm, self.n)
        if log_k and np.all(self.k > 0):
            k = np.exp(np.interp(wl, self.wavelength_nm, np.log(self.k)))
        else:
            k = np.interp(wl, self.wavelength_nm, self.k)
        return n, k


@lru_cache(maxsize=None)
def load_nk(name: str) -> NKTable:
    path = NK_DIR / f"{name}.csv"
    with path.open() as handle:
        rows = [(float(r["wavelength_nm"]), float(r["n"]), float(r["k"])) for r in csv.DictReader(handle)]
    data = np.array(rows)
    return NKTable(name, data[:, 0], data[:, 1], data[:, 2])


@lru_cache(maxsize=1)
def sources() -> dict:
    return json.loads((NK_DIR / "SOURCES.json").read_text())


def absorption_coefficient_per_cm(wavelength_nm: np.ndarray, k: np.ndarray) -> np.ndarray:
    return 4.0 * np.pi * np.asarray(k) / (np.asarray(wavelength_nm) * 1e-7)


def shifted_perovskite_nk(
    wavelength_nm: np.ndarray,
    target_gap_eV: float,
    *,
    dataset: str,
    base_gap_eV: float,
    anchor_alpha_per_cm: float,
    urbach_energy_meV: float,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Measured perovskite n,k moved to another band gap.

    The spectrum is shifted rigidly along the wavelength axis (Albrecht 2016,
    Manzoor 2018). Below the photon energy where the absorption coefficient
    drops to the anchor value, an Urbach tail replaces the tabulated k, which
    ellipsometry cannot resolve there and which controls the thermal emission.
    """
    wl = np.asarray(wavelength_nm, dtype=float)
    shift_nm = HC_EV_NM / base_gap_eV - HC_EV_NM / target_gap_eV
    n, k = load_nk(dataset).at(wl + shift_nm)

    alpha = absorption_coefficient_per_cm(wl, k)
    edge_nm = HC_EV_NM / target_gap_eV
    below = np.where((wl > edge_nm - 150.0) & (alpha < anchor_alpha_per_cm))[0]
    if below.size == 0 or below[0] == 0:
        raise ValueError("absorption edge not found inside the wavelength grid")
    i = int(below[0])
    # log-linear interpolation of alpha in photon energy between the two bracketing points
    e_hi, e_lo = HC_EV_NM / wl[i - 1], HC_EV_NM / wl[i]
    a_hi, a_lo = alpha[i - 1], max(alpha[i], 1e-30)
    frac = (np.log(anchor_alpha_per_cm) - np.log(a_lo)) / (np.log(a_hi) - np.log(a_lo))
    anchor_eV = e_lo + frac * (e_hi - e_lo)

    energy = HC_EV_NM / wl
    tail = anchor_alpha_per_cm * np.exp((energy - anchor_eV) / (urbach_energy_meV * 1e-3))
    use_tail = energy < anchor_eV
    alpha = np.where(use_tail, tail, alpha)
    k = alpha * wl * 1e-7 / (4.0 * np.pi)
    return n, k, {"shift_nm": float(shift_nm), "urbach_anchor_eV": float(anchor_eV)}

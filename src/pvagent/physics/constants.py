"""Physical constants (CODATA values via SciPy) and unit helpers."""

from scipy.constants import c, e as q, h, k as k_B

HC_EV_NM = h * c / q * 1e9  # 1239.84 eV nm

A_M2_TO_MA_CM2 = 0.1  # 1 A/m2 = 0.1 mA/cm2
W_M2_TO_MW_CM2 = 0.1
OHM_CM2_TO_OHM_M2 = 1e-4


def thermal_voltage(temperature_K: float) -> float:
    return k_B * temperature_K / q


def ev_to_nm(energy_eV: float) -> float:
    return HC_EV_NM / energy_eV


def nm_to_ev(wavelength_nm: float) -> float:
    return HC_EV_NM / wavelength_nm


__all__ = [
    "c",
    "q",
    "h",
    "k_B",
    "HC_EV_NM",
    "A_M2_TO_MA_CM2",
    "W_M2_TO_MW_CM2",
    "OHM_CM2_TO_OHM_M2",
    "thermal_voltage",
    "ev_to_nm",
    "nm_to_ev",
]

"""Planar optical stacks solved with Solcore's transfer-matrix code."""

from __future__ import annotations

import contextlib
import io
import warnings
from dataclasses import dataclass, field

import numpy as np

from ..physics.spectrum import photocurrent_A_m2
from .nk import load_nk, shifted_perovskite_nk

# The rear metal is entered as a finite layer thick enough to be opaque.
OPAQUE_METAL_NM = 300.0


@dataclass
class OpticalLayer:
    role: str
    material: str
    thickness_nm: float
    n: np.ndarray
    k: np.ndarray
    coherent: bool = True


@dataclass
class StackSolution:
    wavelength_nm: np.ndarray
    reflectance: np.ndarray
    transmittance: np.ndarray
    absorbed: dict[str, np.ndarray]
    layers: list[dict] = field(default_factory=list)

    def current_mA_cm2(self, values: np.ndarray, max_nm: float | None = None) -> float:
        """Photon-current equivalent of a spectral fraction under AM1.5G."""
        if max_nm is not None:
            values = np.where(self.wavelength_nm <= max_nm, values, 0.0)
        return 0.1 * photocurrent_A_m2(self.wavelength_nm, values)

    def budget_mA_cm2(self, max_nm: float | None = None) -> dict[str, float]:
        """Where the incident photons go, as current densities, up to `max_nm`."""
        out = {f"absorbed_{role}": self.current_mA_cm2(a, max_nm) for role, a in self.absorbed.items()}
        out["reflected"] = self.current_mA_cm2(self.reflectance, max_nm)
        out["transmitted"] = self.current_mA_cm2(self.transmittance, max_nm)
        out["incident"] = self.current_mA_cm2(np.ones_like(self.wavelength_nm), max_nm)
        return out

    def max_conservation_error(self) -> float:
        total = self.reflectance + self.transmittance + sum(self.absorbed.values())
        return float(np.max(np.abs(total - 1.0)))


def solve_stack(layers: list[OpticalLayer], wavelength_nm: np.ndarray) -> StackSolution:
    """Reflectance, transmittance and absorption per layer at normal incidence."""
    with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
        warnings.simplefilter("ignore")
        from solcore.absorption_calculator import OptiStack, calculate_rat

        wl = np.asarray(wavelength_nm, dtype=float)
        stack = OptiStack(
            [[layer.thickness_nm, wl, layer.n, layer.k] for layer in layers], no_back_reflection=False
        )
        rat = calculate_rat(
            stack,
            wl,
            angle=0,
            pol="u",
            coherent=False,
            coherency_list=["c" if layer.coherent else "i" for layer in layers],
            no_back_reflection=False,
        )
    per_layer = np.asarray(rat["A_per_layer"])[1:-1]
    absorbed: dict[str, np.ndarray] = {}
    for layer, values in zip(layers, per_layer):
        absorbed[layer.role] = absorbed.get(layer.role, 0.0) + np.asarray(values, dtype=float)
    return StackSolution(
        wavelength_nm=wl,
        reflectance=np.asarray(rat["R"], dtype=float),
        transmittance=np.asarray(rat["T"], dtype=float),
        absorbed=absorbed,
        layers=[
            {"role": l.role, "material": l.material, "thickness_nm": l.thickness_nm, "coherent": l.coherent}
            for l in layers
        ],
    )


# Dataset files for the materials named in the locked stack.
_DATASET_FILES = {
    "MgF2": "MgF2_RodriguezDeMarcos2017",
    "ITO": "ITO_Minenkov2024_glass",
    "crystalline silicon": "Si_Green2008",
    "Ag": "Ag_JohnsonChristy1972",
}
PEROVSKITE_BASE_DATASET = "Perovskite_Cs25Br20_Manzoor2018"


def wavelength_grid(optics: dict) -> np.ndarray:
    grid = optics["wavelength_grid_nm"]
    return np.arange(grid["start"], grid["stop"] + grid["step"] / 2.0, grid["step"], dtype=float)


def build_screening_stack(
    optics: dict, top_bandgap_eV: float, top_thickness_nm: float, arc_thickness_nm: float
) -> tuple[list[OpticalLayer], np.ndarray, dict]:
    """Layers of the locked SM-1 stack for one candidate."""
    wl = wavelength_grid(optics)
    tuning, subgap = optics["perovskite_bandgap_tuning"], optics["perovskite_subgap_absorption"]
    layers: list[OpticalLayer] = []
    info: dict = {}
    for entry in optics["stack_top_to_bottom"]:
        role, material = entry["role"], entry["material"]
        if role == "antireflection_coating":
            thickness = float(arc_thickness_nm)
        elif role == "top_absorber":
            thickness = float(top_thickness_nm)
        elif role == "rear_reflector":
            thickness = OPAQUE_METAL_NM
        else:
            thickness = float(entry["thickness_nm"])
        if thickness <= 0.0:
            continue
        if role == "top_absorber":
            n, k, info = shifted_perovskite_nk(
                wl,
                top_bandgap_eV,
                dataset=PEROVSKITE_BASE_DATASET,
                base_gap_eV=tuning["base_bandgap_eV"],
                anchor_alpha_per_cm=subgap["anchor_alpha_per_cm"],
                urbach_energy_meV=subgap["urbach_energy_meV"],
            )
        else:
            # silicon's k spans ten decades, so it is interpolated on a log scale
            n, k = load_nk(_DATASET_FILES[material]).at(wl, log_k=(material == "crystalline silicon"))
        layers.append(OpticalLayer(role, material, thickness, n, k, coherent=entry.get("coherent", True)))
    return layers, wl, info

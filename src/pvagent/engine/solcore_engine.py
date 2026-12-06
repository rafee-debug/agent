"""Device engine: Solcore computes every J-V curve and every reported metric.

Two fidelities share one electrical model (two-diode junctions in series):

* detailed_balance - step absorbers, used to reproduce published limits;
* tmm - the locked planar stack solved with Solcore's transfer-matrix optics,
  radiative saturation currents from the simulated EQE (reciprocity) and
  non-radiative losses set by an external radiative efficiency.
"""

from __future__ import annotations

import contextlib
import io
import warnings
from dataclasses import dataclass

import numpy as np

from .. import __version__
from ..optics.stack import build_screening_stack, solve_stack
from ..physics import detailed_balance as db
from ..physics.constants import HC_EV_NM, OHM_CM2_TO_OHM_M2, thermal_voltage
from ..physics.spectrum import am15g_power_W_m2, photocurrent_A_m2, radiative_saturation_current_A_m2

VOLTAGE_STEP_V = 5e-4
INTERNAL_VOLTAGE_STEP_V = 2.5e-4
FA_CM2_TO_A_M2 = 1e-11
SILICON_GAP_EV = 1.12
USABLE_RANGE_NM = 1200.0


def engine_version() -> str:
    import solcore

    return f"pvagent {__version__} / solcore {solcore.__version__}"


@dataclass
class JunctionInput:
    name: str
    bandgap_eV: float | None
    jph: float  # photocurrent, A/m2
    j01: float  # radiative saturation current, A/m2
    ere: float = 1.0
    n_nr: float = 1.0
    j0_total: float | None = None  # A/m2; fixes radiative + non-radiative current (ideality 1) instead of ERE
    material: str | None = None

    def resolved(self, vt: float) -> dict:
        if self.j0_total is not None:
            if self.n_nr != 1.0:
                raise ValueError("a total saturation current is only defined for ideality 1")
            if self.j0_total < self.j01:
                raise ValueError("total saturation current is below the radiative (reciprocity) value")
            j02, ere = self.j0_total - self.j01, self.j01 / self.j0_total
            voc = float(vt * np.log(self.jph / self.j0_total + 1.0))
        else:
            ere = self.ere
            j02, voc = db.nonradiative_j02(self.jph, self.j01, self.ere, self.n_nr, vt)
        return {
            "name": self.name,
            "material": self.material,
            "bandgap_eV": self.bandgap_eV,
            "photocurrent_mA_cm2": 0.1 * self.jph,
            "j01_mA_cm2": 0.1 * self.j01,
            "j02_mA_cm2": 0.1 * j02,
            "nonradiative_ideality": self.n_nr,
            "ere": ere,
            "voc_radiative_V": float(vt * np.log(self.jph / self.j01 + 1.0)),
            "voc_standalone_V": voc,
            "_j02": j02,
        }


def solve_series_with_solcore(junctions: list[dict], temperature_K: float, r_series_ohm_cm2: float) -> dict:
    """J-V curve and maximum power point of series-connected junctions, from Solcore."""
    with warnings.catch_warnings(), contextlib.redirect_stdout(io.StringIO()):
        warnings.simplefilter("ignore")
        from solcore.light_source import LightSource
        from solcore.solar_cell import SolarCell
        from solcore.solar_cell_solver import solar_cell_solver
        from solcore.structure import Junction

        v_top = sum(j["voc_standalone_V"] for j in junctions) + 0.05
        voltages = np.linspace(0.0, v_top, int(round(v_top / VOLTAGE_STEP_V)) + 1)
        v_single = max(j["voc_standalone_V"] for j in junctions) + 0.15
        internal = np.linspace(-(v_top + 0.2), v_single, int(round((2 * v_top + 0.4) / INTERNAL_VOLTAGE_STEP_V)) + 1)
        # Solcore interpolates the reverse branch of a current-limiting junction towards the first
        # tabulated point. One far-negative point keeps that branch flat; without it a mismatched
        # stack reports a short-circuit current slightly above its limiting photocurrent.
        internal = np.concatenate([[-1.0e3], internal])
        cell = SolarCell(
            [
                Junction(
                    kind="2D",
                    T=temperature_K,
                    j01=10.0 * j["j01_mA_cm2"],
                    j02=j["_j02"],
                    n1=1.0,
                    n2=j["nonradiative_ideality"],
                    jsc=10.0 * j["photocurrent_mA_cm2"],
                )
                for j in junctions
            ],
            T=temperature_K,
            R_series=r_series_ohm_cm2 * OHM_CM2_TO_OHM_M2,
        )
        wl = np.linspace(300e-9, 1400e-9, 12)  # required by the option schema; unused with explicit jsc
        solar_cell_solver(
            cell,
            "iv",
            user_options={
                "T_ambient": temperature_K,
                "light_iv": True,
                "mpp": True,
                "voltages": voltages,
                "internal_voltages": internal,
                "wavelength": wl,
                "light_source": LightSource(source_type="standard", version="AM1.5g", x=wl),
                "optics_method": None,
                "radiative_coupling": False,
            },
        )
    iv = cell.iv
    voltage, current = np.asarray(iv["IV"][0]), np.asarray(iv["IV"][1])
    return {
        "voltage_V": voltage,
        "current_A_m2": current,
        "isc": float(iv["Isc"]),
        "voc": float(iv["Voc"]),
        "ff": float(iv["FF"]),
        "pmpp": float(iv["Pmpp"]),
        "vmpp": float(iv["Vmpp"]),
        "impp": float(iv["Impp"]),
        "mpp_on_grid_edge": bool(np.nanargmax(voltage * current) in (0, len(voltage) - 1)),
    }


def _metrics(sol: dict) -> dict:
    return {
        "pce_percent": 100.0 * sol["pmpp"] / am15g_power_W_m2(),
        "voc_V": sol["voc"],
        "jsc_mA_cm2": 0.1 * sol["isc"],
        "ff_percent": 100.0 * sol["ff"],
        "vmpp_V": sol["vmpp"],
        "jmpp_mA_cm2": 0.1 * sol["impp"],
        "pmpp_mW_cm2": 0.1 * sol["pmpp"],
    }


def _independent(junctions: list[dict], vt: float, r_series_ohm_cm2: float) -> dict:
    out = db.series_connected(
        [
            db.DiodeJunction(10.0 * j["photocurrent_mA_cm2"], 10.0 * j["j01_mA_cm2"], j["_j02"], j["nonradiative_ideality"])
            for j in junctions
        ],
        vt,
        r_series_ohm_cm2 * OHM_CM2_TO_OHM_M2,
    )
    return {
        "pce_percent": 100.0 * out["pmpp"] / am15g_power_W_m2(),
        "voc_V": out["voc"],
        "jsc_mA_cm2": 0.1 * out["jsc"],
        "ff_percent": 100.0 * out["ff"],
    }


def _finish(architecture: str, inputs: list[JunctionInput], temperature_K: float, r_series: float) -> dict:
    vt = thermal_voltage(temperature_K)
    junctions = [j.resolved(vt) for j in inputs]
    if architecture == "tandem_4T":
        # Each subcell has its own contacts and operates at its own maximum power point.
        parts = [solve_series_with_solcore([j], temperature_K, r_series) for j in junctions]
        pmpp = sum(p["pmpp"] for p in parts)
        metrics = {
            "pce_percent": 100.0 * pmpp / am15g_power_W_m2(),
            "voc_V": None, "jsc_mA_cm2": None, "ff_percent": None, "vmpp_V": None, "jmpp_mA_cm2": None,
            "pmpp_mW_cm2": 0.1 * pmpp,
        }
        check = [_independent([j], vt, r_series) for j in junctions]
        independent = {"pce_percent": sum(c["pce_percent"] for c in check)}
        iv = {"subcells": [{"voltage_V": p["voltage_V"], "current_A_m2": p["current_A_m2"]} for p in parts]}
        edge = any(p["mpp_on_grid_edge"] for p in parts)
    else:
        sol = solve_series_with_solcore(junctions, temperature_K, r_series)
        metrics = _metrics(sol)
        independent = _independent(junctions, vt, r_series)
        iv = {"voltage_V": sol["voltage_V"], "current_A_m2": sol["current_A_m2"]}
        edge = sol["mpp_on_grid_edge"]
    for j in junctions:
        j.pop("_j02")
    return {
        "metrics": metrics,
        "junctions": junctions,
        "independent_check": independent,
        "iv": iv,
        "mpp_on_grid_edge": edge,
        "temperature_K": temperature_K,
        "series_resistance_ohm_cm2": r_series,
    }


def run_detailed_balance(spec: dict) -> dict:
    """Step-absorber device. See tools.simulation for the accepted spec fields."""
    arch = spec["architecture"]
    temp = float(spec.get("temperature_K", 298.15))
    hemispheres = {"front_only": 1.0, "both_sides": 2.0}[spec.get("emission", "front_only")]
    r_series = float(spec.get("series_resistance_ohm_cm2", 0.0))
    if arch == "single_junction":
        gap = float(spec["bandgap_eV"])
        a = float(spec.get("absorptance", 1.0))
        emissivity = float(spec.get("emissivity", a))
        inputs = [
            JunctionInput(
                "junction", gap, db.step_photocurrent_A_m2(gap, absorptance=a),
                db.step_j0_A_m2(gap, temp, hemispheres, emissivity),
                float(spec.get("ere", 1.0)), float(spec.get("nonradiative_ideality", 1.0)),
            )
        ]
    else:
        top, bottom = float(spec["top_bandgap_eV"]), float(spec["bottom_bandgap_eV"])
        if top <= bottom:
            raise ValueError("the top cell must have the wider band gap")
        a = float(spec.get("top_absorptance", 1.0))
        emissivity = float(spec.get("top_emissivity", a))
        full_top = db.step_photocurrent_A_m2(top)
        inputs = [
            JunctionInput(
                "top", top, a * full_top, db.step_j0_A_m2(top, temp, hemispheres, emissivity),
                float(spec.get("ere_top", 1.0)), float(spec.get("nonradiative_ideality_top", 1.0)),
            ),
            JunctionInput(
                "bottom", bottom, db.step_photocurrent_A_m2(bottom, top) + (1.0 - a) * full_top,
                db.step_j0_A_m2(bottom, temp, hemispheres),
                float(spec.get("ere_bottom", 1.0)), float(spec.get("nonradiative_ideality_bottom", 1.0)),
            ),
        ]
    out = _finish(arch, inputs, temp, r_series)
    out["optics"] = None
    return out


def run_tmm(spec: dict, model: dict) -> dict:
    """Two-terminal tandem on the planar stack of a screening model (see TARGET.lock.json)."""
    optics, electrical = model["optics"], model["electrical"]
    temp = float(spec.get("temperature_K", 298.15))
    top_gap = float(spec["top_bandgap_eV"])
    layers, wl, nk_info = build_screening_stack(
        optics, top_gap, float(spec["top_thickness_nm"]), float(spec["arc_thickness_nm"])
    )
    stack = solve_stack(layers, wl)
    energy = HC_EV_NM / wl[::-1]

    def junction(name: str, role: str, gap: float, params: dict, material: str) -> tuple[JunctionInput, np.ndarray]:
        eqe = np.clip(stack.absorbed[role], 0.0, 1.0) * float(params["collection_efficiency"])
        j01 = radiative_saturation_current_A_m2(energy, eqe[::-1], temp, hemispheres=1.0)
        ideality = float(spec.get(f"nonradiative_ideality_{name}", params["nonradiative_ideality"]))
        j0_fA = spec.get(f"j0_{name}_fA_cm2", params.get("total_saturation_current_fA_cm2"))
        ere = spec.get(f"ere_{name}", params.get("ere"))
        if f"ere_{name}" in spec or j0_fA is None:
            recombination = {"ere": float(ere)}
        else:
            recombination = {"j0_total": float(j0_fA) * FA_CM2_TO_A_M2}
        return JunctionInput(name, gap, photocurrent_A_m2(wl, eqe), j01, n_nr=ideality, material=material, **recombination), eqe

    top, eqe_top = junction("top", "top_absorber", top_gap, electrical["top_subcell"], "lead halide perovskite")
    bottom, eqe_bottom = junction("bottom", "bottom_absorber", SILICON_GAP_EV, electrical["bottom_subcell"], "crystalline silicon")
    r_series = float(spec.get("series_resistance_ohm_cm2", electrical["series_resistance_ohm_cm2"]))
    out = _finish("tandem_2T", [top, bottom], temp, r_series)
    # Photon budget over the range silicon can use; longer wavelengths are reflected by the rear metal.
    budget = stack.budget_mA_cm2(max_nm=USABLE_RANGE_NM)
    parasitic = {k: v for k, v in budget.items() if k.startswith("absorbed_") and k not in ("absorbed_top_absorber", "absorbed_bottom_absorber")}
    out["optics"] = {
        "method": "transfer matrix (Solcore)",
        "layers": stack.layers,
        "perovskite_nk": nk_info,
        "budget_range_nm": [float(wl[0]), USABLE_RANGE_NM],
        "photon_current_budget_mA_cm2": {k: round(v, 4) for k, v in budget.items()},
        "parasitic_absorption_mA_cm2": round(sum(parasitic.values()), 4),
        "incident_photon_current_full_grid_mA_cm2": stack.current_mA_cm2(np.ones_like(wl)),
        "max_conservation_error": stack.max_conservation_error(),
    }
    out["spectra"] = {
        "wavelength_nm": wl, "eqe_top": eqe_top, "eqe_bottom": eqe_bottom, "reflectance": stack.reflectance,
    }
    return out

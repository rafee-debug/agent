"""Normal-incidence TMM with index-matched silicon rear and depth-resolved generation."""
from pathlib import Path
import re

import numpy as np
import solcore
from scipy.constants import c, h, elementary_charge as q
from tmm import absorp_analytic_fn, absorp_in_each_layer, coh_tmm

from ..physics import digest
from .reference import REF, layers, numeric_pairs


def pure_a_absorption(path, wavelengths_nm):
    """SCAPS 3.3 pure-A analytic absorption, in m^-1 on the supplied grid."""
    material = path.read_text("latin1")
    marker = "absorptionmodel pure A material (y=0) : from model\n"
    if material.count(marker) != 1:
        raise ValueError("Expected one active pure-A 'from model' selector")
    section = material.split(marker)[1].split("absorption pure B material", 1)[0]
    terms = {}
    for line in section.splitlines():
        if line.startswith("absorption model A, model : "):
            name = line.split(" : ", 1)[1].strip()
            if name in terms:
                raise ValueError(f"Repeated SCAPS term {name}")
            terms[name] = []
        elif line.startswith("absorption model A, value of parameter "):
            number, value = line.removeprefix("absorption model A, value of parameter ").split(":")
            if int(number) != len(terms[name]) + 1:
                raise ValueError(f"Unexpected parameter order for {name}")
            terms[name].append(float(value))
    sqrt_term = "sqrt(hv-Eg) law (SCAPS traditional)"
    if {k: len(v) for k, v in terms.items()} != {
            "constant background alpha": 1, "constant alpha for hv > Eg": 1,
            sqrt_term: 2, "power law 1": 4, "power law 2": 4}:
        raise ValueError("Unsupported SCAPS pure-A absorption model")
    gap = float(re.search(r"^Eg\s*:\s*(\S+)", material, re.M)[1])
    energy = h*c / (q*np.asarray(wavelengths_nm)*1e-9)
    alpha = np.full_like(energy, terms["constant background alpha"][0])
    alpha += terms["constant alpha for hv > Eg"][0] * (energy > gap)
    for a, b, edge, exponent in [(*terms[sqrt_term], gap, 0.5),
                                 terms["power law 1"], terms["power law 2"]]:
        # Negative SCAPS thresholds specify multiples of the pure-A band gap.
        threshold = -edge*gap if edge < 0 else edge
        alpha += (a + b*threshold/energy) * np.maximum(energy/threshold - 1, 0)**exponent
    return 100 * alpha  # .material parameters are in cm^-1.


def simulate(protocol, thickness, folder):
    widths = layers(protocol, thickness)
    names = list(widths)[:4]
    d = np.array([widths[name] for name in names])
    source = protocol.get("cssnbr3_absorption_source")
    data = Path(solcore.__file__).parent
    si_file = data / "material_data/Si-Material/n.txt"
    spectrum_file = data / "light_source/astmg173.csv"
    si_wl, si_n = np.loadtxt(si_file).T
    astm = np.loadtxt(spectrum_file, delimiter=",", skiprows=2)
    wl, irradiance = astm[:, 0], astm[:, 2]
    # Trapezoid weights for spectral densities on ASTM's nonuniform grid.
    weights = np.gradient(wl)
    weights[[0, -1]] *= 0.5
    power = weights * irradiance
    power *= protocol["incident_W_m2"] / power.sum()
    photons = power * (wl * 1e-9) / (h*c)
    table = {}
    for name in [*names, "Si"]:
        if name == "CsSnBr3" and source is not None:
            if source["kind"] != "scaps_pure_A_from_model":
                raise ValueError(f"Unknown CsSnBr3 absorption source: {source}")
            table[name] = pure_a_absorption(REF / source["file"], wl)
            continue
        lam, alpha = numeric_pairs(REF / f"absorption {name}.txt").T
        # Explicit boundary model: hold first coefficient in the UV, zero past
        # the longest tabulated wavelength. Below-gap losses remain optical losses.
        table[name] = np.interp(wl, lam, alpha, right=0)
    si_depth = sum(list(widths.values())[4:])
    z_si = np.r_[0., np.geomspace(0.02, si_depth, 750)]
    z_pv = np.linspace(0, thickness, 251)
    g_si, g_pv = np.zeros_like(z_si), np.zeros_like(z_pv)
    ledger = []
    for i, lam in enumerate(wl):
        alpha_si = table["Si"][i] * 1e-9  # per nm
        n_si = np.interp(lam*1e-9, si_wl, si_n) + 1j*alpha_si*lam/(4*np.pi)
        films = [protocol["approximate_constant_real_indices"][name]
                 + 1j*table[name][i]*lam*1e-9/(4*np.pi) for name in names]
        fields = coh_tmm("s", [1, *films, n_si], [np.inf, *d, np.inf], 0., lam)
        fractions = np.asarray(absorp_in_each_layer(fields))
        entering = fields["T"]  # Net Poynting flux across the rGO/Si interface.
        exiting = entering * np.exp(-alpha_si*si_depth)
        ledger.append([lam, power[i], fields["R"], *fractions[1:-1],
                       entering, entering-exiting, exiting])
        if lam <= h*c/(1.75*q)*1e9 and fractions[3] > 0:
            shape = absorp_analytic_fn().fill_in(fields, 3).run(z_pv).real
            g_pv += photons[i] * 1e9 * shape
        if lam <= h*c/(1.12*q)*1e9:
            g_si += photons[i] * entering * alpha_si * 1e9 * np.exp(-alpha_si*z_si)
    ledger = np.asarray(ledger)
    # entering_Si is an internal plane, exclude it from the terminal energy balance.
    residual = abs(ledger[:, 2:7].sum(axis=1) + ledger[:, 8:].sum(axis=1) - 1)
    if residual.max() > 1e-8 or np.min(ledger[:, 2:]) < -1e-9:
        raise ArithmeticError("Optical energy ledger failed")
    np.savetxt(folder/"spectral-budget.csv", ledger, delimiter=",",
               header="nm,incident_bin_W_m2,R,A_FTO,A_TiO2,A_CsSnBr3,A_rGO,entering_Si,A_Si,rear_loss", comments="")
    start = widths["FTO"] + widths["TiO2"]
    top_z = np.r_[0., start-1e-5, start+z_pv, start+thickness+1e-5, sum(d)]
    top_g = np.r_[0., 0., g_pv, 0., 0.]
    metrics = {"max_energy_residual": float(residual.max())}
    for cell, pos, g, fraction_col, gap in [
            ("top", top_z, top_g, 5, 1.75), ("bottom", z_si, g_si, 8, 1.12)]:
        expected = np.sum(photons[wl <= h*c/(gap*q)*1e9] * ledger[wl <= h*c/(gap*q)*1e9, fraction_col])
        integral = np.trapz(g, pos*1e-9)
        if not np.isclose(integral, expected, rtol=0.001) or np.min(g) < 0:
            raise ArithmeticError(f"{cell} generation failed photon balance")
        # SCAPS native generation-file units, from the illuminated left edge.
        np.savetxt(folder/f"{cell}.gen", np.c_[pos/1000, g], fmt=["%.11f","%.9E"], delimiter="\t",
                   header="HelioLoop TMM generation\nx (um)\tGeh (#/m3.s)", comments="> ")
        metrics[cell+"_absorbed_mA_cm2"] = float(integral*q/10)
    inputs = [si_file, spectrum_file]
    if source is not None:
        inputs.append(REF / source["file"])
    return {"metrics": metrics, "illumination_inputs_sha256": {f.name: digest(f) for f in inputs}}


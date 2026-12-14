"""One-sun reconstruction for the byte-locked Saygili device only."""
from dataclasses import replace
import json
from pathlib import Path
import re

import numpy as np
from scipy.constants import c, h, elementary_charge
from device_simulator.helioloop_device.model import InterfaceTrap
from device_simulator.helioloop_device.scaps_input import electrical_project, number, section_list
from . import simulate
from ..physics import DECK, EXPECTED, digest, operating_points, write_curve

PHOTONS = DECK.with_name("one-sun-photons.csv")
PHOTON_HASH = "6c7b9177c86511b428ad37bf0c0e1ca7c600e2712fd6c5e869115e6604145845"


def absorption_models(definition):
    # section_list collapses repeated keys. Keep each active pure-A model
    # adjacent to its own parameters, ignoring the pre-3.3.07 compatibility A/B.
    return re.findall(
        rb"absorption model A, model : sqrt[^\n]*\n[^:]+:\s*([\d.eE+-]+)\s*\n"
        rb"[^:]+:\s*([\d.eE+-]+)(?:\s*absorption model A, model : sub bandgap tail\s*\n"
        rb"[^:]+:\s*([\d.eE+-]+))?", definition)


def published_project(deck, rs, protocol, folder):
    if digest(deck) != EXPECTED[DECK]:
        raise ValueError("This deck requires a preregistered native device project")
    raw = Path(deck).read_bytes()
    definition = re.search(rb"(?ms)^>> begin of problem definition file[^\n]*\n(.*?)^>> end of problem definition file", raw)
    path = folder / "source.def"
    path.write_bytes(definition[1])
    sections = section_list(path, ("interface recombination",))
    data = electrical_project(sections, "Saygili mixed Sn-Pb", protocol["temperature_K"], bias_contact=-1)
    sheets = [b for name, b in sections if name == "interface recombination"]
    layers = [b for name, b in sections if name == "layer"]
    # N [m^-2] * sigma [m^2] * v [m/s] -> cm/s. Preserve both sides.
    traps = []
    speeds = []
    for i, b in enumerate(sheets):
        if (number(b, "Reference for defect energy") != 3 or b["type"] != "neutral"
                or b["energy distribution"] != "single"):
            raise ValueError("Expected a neutral level above the higher valence edge")
        capture = [number(b, "N") * number(b, f"sigma_{carrier}{side}")
                   * number(layers[j], f"v_th_{carrier}") * 100
                   for carrier in ("n", "p") for j, side in ((i, "left"), (i+1, "right"))]
        traps.append(InterfaceTrap(*capture, number(b, "Et")))
        # Keep the legacy scalar for comparison only. The solver uses the sheet above.
        sn, _, sp, _ = capture
        speeds.append(2 * sn * sp / (sn + sp))

    if digest(PHOTONS) != PHOTON_HASH:
        raise ValueError("Locked one-sun photon bins changed")
    wavelength, flux = np.loadtxt(PHOTONS, delimiter=",", skiprows=1).T
    incident = protocol["incident_W_m2"] * 1e-4
    energy = h*c/(wavelength*1e-9)
    if not np.isclose(energy @ flux, incident, rtol=1e-6, atol=0):
        raise ValueError("Locked spectrum differs from the incident power")
    contact = next(b for name, b in sections if name == "back contact")
    settings = next(b for name, b in sections if name == "working point")
    coefficients = absorption_models(definition[1])
    widths = np.array([layer.width_um for layer in data.layers]) * 1e-4
    alpha = []
    for b, (a, beta, tail) in zip(layers, coefficients, strict=True):
        gap = number(b, "Eg")
        ratio = energy / (elementary_charge * gap)
        coeff = (float(a) + float(beta)/ratio) * np.sqrt(np.maximum(ratio - 1, 0))
        if tail:
            # Tangent join for the locked square-root law (beta is negligible).
            join = float(tail) / (2 * gap)
            low = ratio < 1 + join
            at_join = (float(a) + float(beta)/(1 + join)) * np.sqrt(join)
            coeff[low] = at_join * np.exp((ratio[low] - 1 - join) * gap / float(tail))
        alpha.append(coeff)
    front_flux = flux * number(contact, "filter value")
    # Rfront belongs to the illuminated face. This deck has no rear reflector.
    if settings["illuminated from"] != "left" or "internal Rback" in settings:
        raise ValueError("Unsupported optical boundary conditions")
    # Keep both one-sided generation limits at each material boundary.
    profile = []
    start = 0.0
    prior = np.zeros_like(flux)
    for a, width in zip(alpha, widths):
        end = start + width*1e4
        for x in np.linspace(start, end, 81):
            depth = prior + a * (x-start)*1e-4
            local = front_flux * np.exp(-depth)
            if profile and x == start:
                x = np.nextafter(x, end)
            profile.append((float(x), float(a @ local)))
        start = end
        prior += a * width
    return replace(data, series=rs, interface_s=tuple(speeds), interface_traps=tuple(traps),
                   generation_profile=tuple(profile), profile_incident_power=incident), PHOTON_HASH


def device_run(rs, protocol, folder, case):
    from device_simulator.helioloop_device import Project

    if "staged_project" in case:
        project = replace(Project.from_dict(json.loads(Path(case["staged_project"]).read_bytes())), series=rs)
        polarity = case["device_bias_sign"]
        spectrum_hash = None
    else:
        project, spectrum_hash = published_project(case.get("staged_deck", DECK), rs, protocol, folder)
        polarity = -1  # published positive bias on the left, engine bias on the right
    if project.temperature != protocol["temperature_K"]:
        raise ValueError("Device temperature differs from the protocol")
    project.save(folder/"project.json")
    bias = polarity * np.linspace(-0.2, 1.2, 141)
    native = simulate(project.to_dict(), bias, light_ramp=np.geomspace(1e-42, 1, 90))
    (folder/"native.json").write_text(json.dumps(native, allow_nan=False), encoding="utf-8")
    if not np.isclose(native["incident_W_cm2"] * 1e4, protocol["incident_W_m2"], rtol=1e-6):
        raise ValueError("Device illumination differs from the protocol")
    v = polarity * np.asarray(native["terminal_voltage_V"])
    j = -polarity * 1000 * np.asarray(native["current_density_A_cm2"])
    write_curve(folder, v, j)
    return {"metrics": operating_points(v, j, protocol["incident_W_m2"]), "bias_sign": polarity,
            "photon_bins_sha256": spectrum_hash, "engine": "helioloop_device"}

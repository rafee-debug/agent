"""One-sun reconstruction for the byte-locked Saygili device only."""
from dataclasses import replace
import json
from pathlib import Path
import re

import numpy as np
from scipy.constants import c, h, elementary_charge
from device_simulator.helioloop_device.scaps_input import electrical_project, number, section_list
from . import simulate
from ..physics import DECK, EXPECTED, digest, operating_points, write_curve


def published_project(deck, rs, protocol, folder):
    from importlib.util import find_spec

    if digest(deck) != EXPECTED[DECK]:
        raise ValueError("This deck requires a preregistered native device project")
    raw = Path(deck).read_bytes()
    definition = re.search(rb"(?ms)^>> begin of problem definition file[^\n]*\n(.*?)^>> end of problem definition file", raw)
    path = folder / "source.def"
    path.write_bytes(definition[1])
    sections = section_list(path, ("interface recombination",))
    data = electrical_project(sections, "Saygili mixed Sn-Pb", protocol["temperature_K"], bias_contact=-1)
    sheets = [b for name, b in sections if name == "interface recombination"]
    # The engine represents each sheet by a single midgap capture speed.
    # Use the harmonic mean of electron and hole speeds for equal excess densities.
    speeds = []
    for b in sheets:
        # Both adjacent layers use 1e7 cm/s thermal velocities in this locked deck.
        sn = number(b, "N") * number(b, "sigma_nleft") * 1e7
        sp = number(b, "N") * number(b, "sigma_pleft") * 1e7
        speeds.append(2 * sn * sp / (sn + sp))

    source = Path(find_spec("solcore").origin).parent / "light_source/astmg173.csv"
    astm = np.loadtxt(source, delimiter=",", skiprows=2)
    wavelength, irradiance = astm[:, 0], astm[:, 2]
    weights = np.gradient(wavelength)
    weights[[0, -1]] *= 0.5
    incident = protocol["incident_W_m2"] * 1e-4
    power = irradiance * weights
    energy = h*c/(wavelength*1e-9)
    flux = incident * power / power.sum() / energy
    layers = [b for name, b in sections if name == "layer"]
    contact = next(b for name, b in sections if name == "back contact")
    settings = next(b for name, b in sections if name == "working point")
    # Active above-gap pure-A square-root coefficients (cm^-1). The absorber's
    # 2.5 meV subgap tail is omitted in this reconstruction.
    coefficients = re.findall(rb"absorption model A, model : sqrt[^\n]*\n[^:]+:\s*([\d.eE+-]+)\s*\n[^:]+:\s*([\d.eE+-]+)", definition[1])
    widths = np.array([layer.width_um for layer in data.layers]) * 1e-4
    alpha = []
    for b, (a, beta) in zip(layers, coefficients, strict=True):
        ratio = energy / (elementary_charge * number(b, "Eg"))
        alpha.append((float(a) + float(beta)/ratio) * np.sqrt(np.maximum(ratio - 1, 0)))
    optical_depth = np.asarray(alpha) * widths[:, None]
    total = optical_depth.sum(axis=0)
    front_flux = flux * number(contact, "filter value")
    reflection = number(settings, "internal Rfront")
    # Prompt front transmission and a single reflected return from the rear.
    # Keep both one-sided generation limits at each material boundary.
    profile = []
    start = 0.0
    prior = np.zeros_like(total)
    for a, tau, width in zip(alpha, optical_depth, widths):
        end = start + width*1e4
        for x in np.linspace(start, end, 81):
            depth = prior + a * (x-start)*1e-4
            local = front_flux * (np.exp(-depth) + reflection*np.exp(depth - 2*total))
            if profile and x == start:
                x = np.nextafter(x, end)
            profile.append((float(x), float(a @ local)))
        start = end
        prior += tau
    return replace(data, series=rs, interface_s=tuple(speeds), generation_profile=tuple(profile),
                   profile_incident_power=incident), digest(source)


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
            "astm_sha256": spectrum_hash, "engine": "helioloop_device"}

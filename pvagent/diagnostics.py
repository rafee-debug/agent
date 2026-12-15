"""Finite, read-only probes for the locked Saygili single-junction baseline."""
import json
import math
from pathlib import Path
import tempfile

import numpy as np
from scipy.constants import Boltzmann, c, elementary_charge as Q, h

from device_simulator.helioloop_device import Project
from device_simulator.helioloop_device.scaps_input import number, section_list
from .device_simulator import published
from .physics import DECK, EXPECTED, ROOT, check_inputs, digest

SIMULATOR = ROOT / "device_simulator"
CONTROLS = (SIMULATOR / "examples/cds-cdte.json",
            SIMULATOR / "validation/data/perovskite/project.json")
SAMPLES = SIMULATOR / "validation/data/saygili-short-circuit.json"


def _deck():
    """Read first (pure A) values directly, independent of the production importer."""
    text = DECK.read_text("latin1")
    definition = text.split(">> begin of problem definition file\n")[1].split(">> end of")[0]
    actions = text.split(">> begin of action list file\n")[1].split(">> end of")[0]
    groups = {}
    for line in (definition + "\naction list\n" + actions).splitlines():
        line = line.strip()
        if not line or line.startswith((">", "#", "/")) or line.endswith("illumination specified"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            block = {}
            groups.setdefault(key, []).append(block)
        else:
            # Repeated pure-A model parameters include a separate Urbach tail.
            block.setdefault(key.strip(), []).append(value.strip())
    return groups


def _value(block, name, index=0):
    return float(block[name][index].split()[0])


def _compare(rows, field, expected, observed, *, rtol=1e-11, **details):
    if isinstance(expected, (int, float)) and isinstance(observed, (int, float)):
        passed = math.isclose(expected, observed, rel_tol=rtol)
    else:
        passed = expected == observed
    rows.append(dict(field=field, expected=expected, observed=observed, passed=passed, **details))


def _parsed(source):
    parsed = {}
    for group, block in section_list(source, ("interface recombination",)):
        parsed.setdefault(group, []).append(block)
    return parsed


def _parameters(deck, project, source):
    """Check source values individually, then the actual (sometimes lossy) projection."""
    rows = []
    parsed = _parsed(source)
    fields = {
        "layer": ("d", "Na(uniform)", "Nd(uniform)", "Eg", "chi", "eps", "Nc", "Nv",
                  "mu_n", "mu_p", "K_rad", "c_n_auger", "c_p_auger", "v_th_n", "v_th_p"),
        "srhrecombination": ("Nt(uniform)", "sigma_n", "sigma_p", "Et", "Reference for defect energy"),
        "interface recombination": ("N", "sigma_nleft", "sigma_nright", "sigma_pleft",
                                    "sigma_pright", "Et", "Reference for defect energy"),
        "back contact": ("Sn", "Sp", "flatband", "filter value"),
        "front contact": ("Sn", "Sp", "flatband", "Fi_m"),
        "working point": ("Series resistance", "Rs [Ohm.m2]", "Shunt conductance",
                          "Gsh [S/m2]", "voltage V applied to", "cell reference system",
                          "internal Rfront", "internal Tfront"),
    }
    for group, names in fields.items():
        blocks = parsed.get(group, [])
        _compare(rows, group+".count", len(deck[group]), len(blocks))
        for i, block in enumerate(deck[group]):
            for name in names:
                try:
                    actual = number(blocks[i], name)
                except (IndexError, ValueError):
                    actual = None
                _compare(rows, f"{group}[{i}].{name}", _value(block, name), actual)
    _compare(rows, "layer_count", len(deck["layer"]), len(project.layers))
    for i, layer in enumerate(project.layers[:len(deck["layer"])]):
        b = deck["layer"][i]
        trap = deck["srhrecombination"][i]
        prefix = f"layers[{i}]."
        expected = {"name": b["name"][0], "width_um": _value(b, "d") * 1e6,
                    "doping": (_value(b, "Nd(uniform)") - _value(b, "Na(uniform)")) / 1e6,
                    "eg": _value(b, "Eg"), "chi": _value(b, "chi"), "eps": _value(b, "eps"),
                    "nc": _value(b, "Nc") / 1e6, "nv": _value(b, "Nv") / 1e6,
                    "mu_n": _value(b, "mu_n") * 1e4, "mu_p": _value(b, "mu_p") * 1e4,
                    "radiative": _value(b, "K_rad") * 1e6, "auger_n": _value(b, "c_n_auger") * 1e12,
                    "auger_p": _value(b, "c_p_auger") * 1e12}
        for name, value in expected.items():
            _compare(rows, prefix + name, value, getattr(layer, name))
        _compare(rows, prefix + "trap_count", 1, len(layer.traps))
        if layer.traps:
            t = layer.traps[0]
            # Locked neutral levels above Ev. The importer stores effective lifetimes.
            ei = expected["eg"]/2 + Boltzmann*project.temperature/(2*Q)*math.log(expected["nv"]/expected["nc"])
            _compare(rows, prefix + "charge", trap["leveltype"][0], t.charge)
            _compare(rows, prefix + "offset_ev", _value(trap, "Et") - ei, t.offset_ev)
            for carrier in ("n", "p"):
                rate = _value(trap, "Nt(uniform)") * _value(trap, "sigma_"+carrier) * _value(b, "v_th_"+carrier)
                _compare(rows, prefix + "tau_"+carrier, 1/rate, getattr(t, "tau_"+carrier))
    for side, group in (("left", "back contact"), ("right", "front contact")):
        b = deck[group][0]
        for speed, observed in zip(("Sn", "Sp"), getattr(project, side+"_contact")):
            _compare(rows, side+"."+speed, _value(b, speed)*100, observed)
        work = None if _value(b, "flatband") else _value(b, "Fi_m")
        _compare(rows, side+".work_function", work, getattr(project, side+"_work_function"))
    wp = deck["working point"][0]
    _compare(rows, "series", _value(wp, "Rs [Ohm.m2]")*1e4, project.series)
    _compare(rows, "shunt_conductance", _value(wp, "Gsh [S/m2]")/1e4, project.shunt_conductance)
    _compare(rows, "temperature", _value(deck["action list"][0], "Temperature"), project.temperature)
    _compare(rows, "sheet_count", len(deck["interface recombination"]), len(project.interface_s))
    for i, b in enumerate(deck["interface recombination"][:len(project.interface_s)]):
        sn, sp = [_value(b, "N") * _value(b, f"sigma_{k}left") *
                  _value(deck["layer"][i], "v_th_"+k)*100 for k in ("n", "p")]
        _compare(rows, f"interface_s[{i}]", 2/(1/sn + 1/sp), project.interface_s[i])
        if project.interface_traps:
            t = project.interface_traps[i]
            _compare(rows, f"sheet[{i}].above_ev", _value(b, "Et"), t.above_ev)
            for k in ("n", "p"):
                for j, side in ((i, "left"), (i+1, "right")):
                    speed = _value(b, "N") * _value(b, f"sigma_{k}{side}") * _value(deck["layer"][j], "v_th_"+k)*100
                    _compare(rows, f"sheet[{i}].s{k}_{side}", speed, getattr(t, f"s{k}_{side}"))
    return rows


def _units(deck, project, source):
    """Round-trip simulator quantities to SI, retaining the signed decade error."""
    rows = []
    parsed = _parsed(source)

    def si(i, name, group, field, unit, recovered):
        block = deck[group][i]
        raw = _value(block, field)
        ratio = recovered/raw if raw else None
        decades = math.log10(abs(ratio)) if ratio else None
        _compare(rows, name+".unit", unit, parsed[group][i][field].split()[-1])
        _compare(rows, name, raw, recovered, ratio=ratio, log10_abs_ratio=decades)

    for i, layer in enumerate(project.layers):
        name = f"layer[{i}]."
        b = deck["layer"][i]
        si(i, name+"width", "layer", "d", "[m]", layer.width_um/1e6)
        si(i, name+"Eg", "layer", "Eg", "[eV]", layer.eg)
        si(i, name+"Nd", "layer", "Nd(uniform)", "[/m^3]", layer.doping*100**3 + _value(b, "Na(uniform)"))
        si(i, name+"Na", "layer", "Na(uniform)", "[/m^3]", _value(b, "Nd(uniform)") - layer.doping*100**3)
        si(i, name+"radiative", "layer", "K_rad", "[m^3/s]", layer.radiative/100**3)
        for key in ("Nc", "Nv"):
            si(i, name+key, "layer", key, "[/m^3]", getattr(layer, key.lower())*100**3)
        trap = deck["srhrecombination"][i]
        for k in ("n", "p"):
            si(i, name+"mu_"+k, "layer", "mu_"+k, "[m^2/Vs]", getattr(layer, "mu_"+k)/100**2)
            si(i, name+"auger_"+k, "layer", "c_"+k+"_auger", "[m^6/s]", getattr(layer, "auger_"+k)/100**6)
            product = 1/(getattr(layer.traps[0], "tau_"+k) * _value(b, "v_th_"+k))
            si(i, name+"Nt_"+k, "srhrecombination", "Nt(uniform)", "[/m^3]", product/_value(trap, "sigma_"+k))
            si(i, name+"sigma_"+k, "srhrecombination", "sigma_"+k, "[m^2]", product/_value(trap, "Nt(uniform)"))
    for i, b in enumerate(deck["interface recombination"]):
        for k in ("n", "p"):
            for j, side in ((i, "left"), (i+1, "right")):
                sigma = f"sigma_{k}{side}"
                if project.interface_traps:
                    speed = getattr(project.interface_traps[i], f"s{k}_{side}")
                else:
                    # Undo the harmonic mean at the deck's capture ratio.
                    other = "p" if k == "n" else "n"
                    ratio = _value(b, sigma)/_value(b, f"sigma_{other}{side}")
                    speed = project.interface_s[i]*(1+ratio)/2
                product = speed/100/_value(deck["layer"][j], "v_th_"+k)
                si(i, f"sheet[{i}].{sigma}", "interface recombination", sigma, "[m^2]", product/_value(b, "N"))
                si(i, f"sheet[{i}].N_{k}{side}", "interface recombination", "N", "[/m^2]", product/_value(b, sigma))
    return rows


def _native_samples():
    samples = json.loads(SAMPLES.read_bytes())
    if samples["deck_sha256"] != EXPECTED[DECK]:
        raise ValueError("Unmatched SCAPS control")
    return samples


def _interfaces(deck, project, source):
    rows = []
    # VALIDATION.md: Sesame is the closest heterojunction, perovskite the
    # closest material. Neither control exercises a recombination sheet.
    for path in CONTROLS:
        control = Project.load(path)
        _compare(rows, path.stem+".sheet_count", 0, len(control.interface_traps or control.interface_s),
                 control=control.name, layer_gaps_eV=[l.eg for l in control.layers])
    vt = Boltzmann*project.temperature/Q
    for i, sample in enumerate(_native_samples()["interfaces"]):
        layer = project.layers[i+1]
        ni = math.sqrt(layer.nc*layer.nv)*math.exp(-layer.eg/(2*vt))
        n, p = sample["right_n_cm3"], sample["right_p_cm3"]
        speed = project.interface_s[i]
        # Evaluate the old right-cell SRH law on the native one-sided
        # interface densities at zero applied bias, in mA/cm².
        current = Q*1000*speed*(n*p-ni**2)/(n+p+2*ni)
        native = sample["js_mA_cm2"]
        active = current
        if project.interface_traps:
            # Independently balance capture and thermal emission on the two
            # sides at the native operating point, without solving a J-V curve.
            trap = project.interface_traps[i]
            pair = project.layers[i:i+2]
            level = max(-l.chi-l.eg for l in pair) + trap.above_ev
            cn = cp = en = ep = 0.
            for material, side in zip(pair, ("left", "right")):
                sn, sp = getattr(trap, "sn_"+side), getattr(trap, "sp_"+side)
                cn += sn*sample[side+"_n_cm3"]
                cp += sp*sample[side+"_p_cm3"]
                en += sn*material.nc*math.exp((level+material.chi)/vt)
                ep += sp*material.nv*math.exp((-material.chi-material.eg-level)/vt)
            active = Q*1000*(cn*cp-en*ep)/(cn+cp+en+ep)
        _compare(rows, f"sheet[{i}].js_mA_cm2", native, active, rtol=0.002,
                 interface=deck["interface properties"][i]["interfacename"][0],
                 harmonic_cm_s=speed, right_only_mA_cm2=current, native_mA_cm2=native,
                 harmonic_understates=current < native, two_sided=bool(project.interface_traps))
    return rows


def _optics(deck, project, source):
    rows = []
    actions = deck["action list"][0]
    wp = deck["working point"][0]
    contact = deck["back contact"][0]
    _compare(rows, "illumination", "left", wp["illuminated from"][0])
    _compare(rows, "spectrum", "AM1_5G 1 sun.spe", actions["incident spectrum from file"][0])
    for key, value in (("dark", 0), ("spectrum cut off", 0), ("neutral density", 0),
                       ("transmission", 100), ("attenuation", 100)):
        _compare(rows, key, value, _value(actions, key))
    nm, photons = np.loadtxt(published.PHOTONS, delimiter=",", skiprows=1).T
    energy = (h*c*1e9)/nm
    _compare(rows, "incident_W_cm2", float(energy @ photons), project.profile_incident_power, rtol=1e-6)
    # Independent forward photon balance and spatial samples, including
    # both one-sided limits at the two abrupt boundaries.
    photons *= _value(contact, "filter value")
    samples = _native_samples()["generation_cm3_s"]
    models = published.absorption_models(source.read_bytes())
    profile = np.asarray(project.generation_profile)
    start = 0.
    for i, layer in enumerate(deck["layer"]):
        prefix = f"layer[{i}]."
        gap = _value(layer, "Eg")
        a = _value(layer, "absorption model A, value of parameter 1")
        beta = _value(layer, "absorption model A, value of parameter 2")
        tail = _value(layer, "absorption model A, value of parameter 1", 1) if i == 0 else 0.
        for key, value, parsed in zip(("A", "B", "tail_eV"), (a, beta, tail), models[i]):
            _compare(rows, prefix+key, value, float(parsed or 0))
        e = energy/Q
        delta = np.maximum(e-gap, tail/2)
        alpha = (a + beta*gap/(gap+delta)) * np.sqrt(delta/gap)
        if tail:
            alpha *= np.exp(np.minimum((e-gap)/tail-0.5, 0))
        width = _value(layer, "d")*100
        stop = start + width*1e4
        x, g = profile[81*i:81*(i+1)].T
        _compare(rows, prefix+"start_um", start, float(x[0]))
        _compare(rows, prefix+"stop_um", stop, float(x[-1]))
        expected = np.exp(-np.outer((x-start)*1e-4, alpha)) @ (alpha*photons)
        _compare(rows, prefix+"profile_matches", True, bool(np.allclose(g, expected, rtol=1e-9, atol=0)),
                 max_relative_error=float(np.max(abs(g/expected-1))))
        absorbed = photons * -np.expm1(-alpha*width)
        integral = np.sum((g[1:]+g[:-1])*np.diff(x))*5e-5
        _compare(rows, prefix+"absorbed_cm2_s", float(absorbed.sum()), float(integral), rtol=5e-4)
        for depth, value in samples[i]:
            _compare(rows, prefix+f"G_cm3_s@{depth}um", value, float(np.interp(depth, x, g)), rtol=0.002)
        photons -= absorbed
        start = stop
    _compare(rows, "profile_points", 81*len(deck["layer"]), len(profile))
    return rows


CHECKS = {"deck_parameters": _parameters, "units_and_exponents": _units,
          "interface_recombination": _interfaces, "optical_generation": _optics}


def diagnose(check, root, protocol, results):
    """A finding never clears the gate. A corrected projection warrants fresh runs."""
    if "next_protocol_sha256" in protocol and "catalog" in protocol:
        from .investigation import native_probe
        return native_probe(check, protocol, results, root)
    probe = CHECKS[check]
    reference = protocol.get("reference_id")
    case = protocol.get("catalog", {}).get(reference, {})
    row = next((r for r in reversed(results) if r["tool"] == "helioloop_device"
                and r["args"].get("case") == reference
                and r["args"]["rs"] == protocol["reference_rs_ohm_cm2"]), None)
    observation = {"check": check, "passed": False, "restart_baseline": False,
                   "device_call": row.get("call") if row else None}
    if "staged_project" in case or case.get("deck_sha256", EXPECTED[DECK]) != EXPECTED[DECK]:
        return {**observation, "code": "not_published_projection"}
    try:
        check_inputs()
        deck = _deck()
        with tempfile.TemporaryDirectory() as directory:
            fresh_source = Path(directory)/"source.def"
            fresh, _ = published.published_project(DECK, protocol["reference_rs_ohm_cm2"],
                                                   protocol, Path(directory))
            project, source = fresh, fresh_source
            if row and row.get("files"):
                folder = (root/row["output"]["curve"]).resolve().parent
                for path in (folder/"project.json", folder/"source.def"):
                    if row["files"][path.relative_to(root).as_posix()] != digest(path):
                        raise ValueError("Changed baseline inputs")
                project, source = Project.load(folder/"project.json"), folder/"source.def"
            rows = probe(deck, project, source)
            passed = all(r["passed"] for r in rows)
            if not passed and source != fresh_source:
                # Only an independently rechecked change to the failed projection
                # permits a restart. A miss alone never schedules a blind retry.
                rebuilt = probe(deck, fresh, fresh_source)
                observation["restart_baseline"] = all(r["passed"] for r in rebuilt)
                failures = {r["field"] for r in rows if not r["passed"]}
                observation["rechecked"] = [r for r in rebuilt if r["field"] in failures]
            observation.update(passed=passed, observations=rows)
            json.dumps(observation, allow_nan=False)
            return observation
    except (OSError, KeyError, TypeError, ValueError, IndexError, ArithmeticError, RuntimeError) as exc:
        return {"check": check, "passed": False, "restart_baseline": False,
                "code": "invalid_diagnostic_input", "error_type": type(exc).__name__}

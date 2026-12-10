"""Import the uniform electrical subset of SCAPS 3.3 .def files into a dark project."""

from pathlib import Path
import re
from scipy.constants import Boltzmann, elementary_charge
from .model import Layer, Project, Trap


def number(block, key):
    try:
        return float(block[key].split()[0])
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError(f"Missing or invalid SCAPS field {key}") from exc


def uniform(block, key):
    values = block.get(key, "").split()
    if len(values) < 10 or values[7] not in ("0", "1"):
        raise ValueError(f"Unsupported grading for {key}")
    return number(block, key)


def section_list(path, extra_sections=()):
    text = Path(path).read_text("latin1")
    if ">> begin of " in text.lower():
        raise ValueError("Export a separate SCAPS problem definition (.def)")
    allowed = {
        "convergence",
        "back contact",
        "layer",
        "srhrecombination",
        "interface properties",
        "front contact",
        "working point",
    }
    sections = []
    for line in map(str.strip, text.splitlines()):
        if not line or line.startswith((">", "/", "#")):
            continue
        if ":" not in line:
            if line not in allowed and line not in extra_sections:
                raise ValueError(f"Unsupported SCAPS section {line}")
            sections.append((line, {}))
            continue
        if not sections:
            raise ValueError("Field before first SCAPS section")
        key, value = map(str.strip, line.split(":", 1))
        if "tunnel" in key.lower() and float(value.split()[0]) != 0:
            raise ValueError(f"Active {key} requires a tunneling model")
        block = sections[-1][1]
        if key in block and not (
            "absorption" in key.lower() or key.startswith("pure ")
        ):
            raise ValueError(f"Repeated electrical field {key}")
        block[key] = value
    return sections


def read_scaps_electrical(path, temperature=300.0):
    """Read layer, contact, resistance and discrete trap inputs. Import optics separately."""
    return electrical_project(section_list(path), Path(path).stem, temperature)


def electrical_project(sections, name, temperature, bias_contact=1):
    """Map uniform electrical fields. The caller supplies optics and the terminal convention."""
    layers = []
    traps = []
    contacts = {}
    settings = None
    vt = Boltzmann * temperature / elementary_charge
    for section, b in sections:
        if section == "layer":
            comp = b.get("composition grading", "").split()
            if len(comp) < 10 or any(float(comp[k]) != 0 for k in (0, 1, 5, 6, 7)):
                raise ValueError("Only uniform pure-A composition is supported")
            for key in b:
                if any(s in key.lower() for s in ("profile", "metastab", "from file")):
                    raise ValueError(f"Unsupported electrical profile {key}")
            l = Layer(
                name=b["name"],
                width_um=number(b, "d") * 1e6,
                doping=(uniform(b, "Nd(uniform)") - uniform(b, "Na(uniform)")) * 1e-6,
                eg=uniform(b, "Eg"),
                chi=uniform(b, "chi"),
                eps=uniform(b, "eps"),
                nc=uniform(b, "Nc") * 1e-6,
                nv=uniform(b, "Nv") * 1e-6,
                mu_n=uniform(b, "mu_n") * 1e4,
                mu_p=uniform(b, "mu_p") * 1e4,
                radiative=uniform(b, "K_rad") * 1e6,
                auger_n=uniform(b, "c_n_auger") * 1e12,
                auger_p=uniform(b, "c_p_auger") * 1e12,
                alpha=0.0,
                traps=(),
            )
            layers.append(l)
            traps.append([])
            thermal_n, thermal_p = uniform(b, "v_th_n"), uniform(b, "v_th_p")
        elif section == "srhrecombination":
            if (
                not layers
                or b.get("profile") != "homogenous"
                or b.get("energy distribution") != "single"
            ):
                raise ValueError(
                    "Only homogeneous, single-energy SRH levels are supported"
                )
            charge = b.get("leveltype", "").strip().lower()
            if charge not in ("neutral", "donor", "acceptor") or not re.fullmatch(
                re.escape(charge) + r"\s*\(\s*1\s+level\(s\)\s*\)",
                b.get("type", ""),
                re.I,
            ):
                raise ValueError("Multilevel or unsupported SRH charge state")
            nt = uniform(b, "Nt(uniform)")
            if nt == 0:
                continue
            sn, sp = number(b, "sigma_n"), number(b, "sigma_p")
            if min(nt, thermal_n, thermal_p, sn, sp) <= 0:
                raise ValueError("Unsupported capture kinetics")
            import math

            level = number(b, "Et")
            ei = l.eg / 2 + vt / 2 * math.log(l.nv / l.nc)
            reference = number(b, "Reference for defect energy")
            if reference == 0:
                level -= ei
            elif reference == 2:
                level = l.eg - ei - level
            elif reference != 1:
                raise ValueError("Unsupported defect energy reference")
            traps[-1].append(
                Trap(
                    1 / (nt * sn * thermal_n),
                    1 / (nt * sp * thermal_p),
                    level,
                    nt * 1e-6 if charge != "neutral" else 0.0,
                    charge,
                )
            )
        elif section in ("back contact", "front contact"):
            if section in contacts:
                raise ValueError("Repeated contact")
            phi = None if number(b, "flatband") == 1 else number(b, "Fi_m")
            contacts[section] = ((number(b, "Sn") * 100, number(b, "Sp") * 100), phi)
        elif section == "working point":
            settings = b
    if (
        set(contacts) != {"back contact", "front contact"}
        or settings is None
        or not layers
    ):
        raise ValueError("Incomplete SCAPS device definition")
    if (
        number(settings, "voltage V applied to") != bias_contact
        or number(settings, "cell reference system") != 1
    ):
        raise ValueError(
            "Export with bias on the right contact and the consumer sign convention"
        )
    from dataclasses import replace

    rs = (
        number(settings, "Rs [Ohm.m2]") * 1e4
        if number(settings, "Series resistance")
        else 0.0
    )
    gs = (
        number(settings, "Gsh [S/m2]") * 1e-4
        if settings.get("Shunt conductance", "0").split()[0] == "1"
        else 0.0
    )
    return Project(
        name,
        tuple(replace(l, traps=tuple(t)) for l, t in zip(layers, traps)),
        temperature=temperature,
        spectrum=(),
        series=rs,
        shunt_conductance=gs,
        left_contact=contacts["back contact"][0],
        left_work_function=contacts["back contact"][1],
        right_contact=contacts["front contact"][0],
        right_work_function=contacts["front contact"][1],
    )

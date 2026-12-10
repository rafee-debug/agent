"""Generate independent matched-input SCAPS experiments from a user installation.
Run from device_simulator after installing editable package. Raw results stay local.
"""

import argparse
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import numpy as np
from helioloop_device.model import MATERIALS, Project, Trap
from helioloop_device.engine import HC, Q

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT.parent / "tandem-reference" / "Silicon Bottom subcell.def"


def cases():
    for name, mat in MATERIALS.items():
        first = replace(mat, name="Emitter", width_um=0.4, doping=1e17, traps=(Trap(),))
        last = replace(mat, name="Base", width_um=4.0, doping=-1e16, traps=(Trap(),))
        project = Project(
            name,
            (first, last),
            mesh_grading=1.6,
            left_contact=(1e7, 1e7),
            right_contact=(1e7, 1e7),
        )
        yield name.lower(), project
        if name == "Silicon":
            yield "silicon-half-flux", replace(project, spectrum=((650.0, 1.6e17),))
            yield "silicon-dark", replace(project, spectrum=())


def set_field(text, key, value):
    result, count = re.subn(
        r"(?m)^" + re.escape(key) + r"\s*:.*$", lambda _: f"{key} : {value}", text
    )
    if count != 1:
        raise ValueError(f"Expected one {key} in deck, found {count}")
    return result


def vector(text, key, value):
    line = re.search(r"(?m)^" + re.escape(key) + r"\s*:(.*)$", text)
    tokens = line[1].split()
    for i in (0, 1, 5, 6):
        tokens[i] = f"{value:.12g}"
    return set_field(text, key, "\t".join(tokens))


def deck(project):
    source = TEMPLATE.read_text("latin1")
    prefix, rest = source.split("\nback contact\n")
    left, rest = rest.split("\nlayer\n", 1)
    blocks, rest = rest.split("\nfront contact\n")
    _, settings = rest.split("\nworking point\n")
    layer, interface = blocks.split("\nlayer\n")[0].split("\ninterface properties\n")
    interface = interface.split("\ninterface recombination\n")[0]

    def contact(speeds):
        block = set_field(left, "Sn", f"{speeds[0] / 100} [m/s]")
        return set_field(block, "Sp", f"{speeds[1] / 100} [m/s]")

    new = []
    for i, l in enumerate(project.layers):
        block = set_field(
            set_field(layer, "name", l.name), "d", f"{l.width_um * 1e-6} [m]"
        )
        vals = {
            "eps": l.eps,
            "Eg": l.eg,
            "chi": l.chi,
            "Nc": l.nc * 1e6,
            "Nv": l.nv * 1e6,
            "mu_n": l.mu_n * 1e-4,
            "mu_p": l.mu_p * 1e-4,
            "Na(uniform)": max(0, -l.doping) * 1e6,
            "Nd(uniform)": max(0, l.doping) * 1e6,
            "K_rad": l.radiative * 1e-6,
            "c_n_auger": l.auger_n * 1e-12,
            "c_p_auger": l.auger_p * 1e-12,
            "v_th_n": 1e5,
            "v_th_p": 1e5,
            "Nt(uniform)": 1e19,
        }
        for key, val in vals.items():
            block = vector(block, key, val)
        for key, val in {
            "Nleft": "1e19 [/m^3]",
            "Nright": "1e19 [/m^3]",
            "Reference for defect energy": "1",
            "Et": "0 [eV]",
            "sigma_n": "1e-18 [m^2]",
            "sigma_p": "1e-18 [m^2]",
        }.items():
            block = set_field(block, key, val)
        if i < len(project.layers) - 1:
            block += "\ninterface properties\n" + interface
        new.append(block)
    settings = set_field(settings, "Series resistance", "0")
    return (
        prefix
        + "\nback contact\n"
        + contact(project.left_contact)
        + "\nlayer\n"
        + "\nlayer\n".join(new)
        + "\nfront contact\n"
        + contact(project.right_contact)
        + "\nworking point\n"
        + settings
    )


def run_case(exe, label, project, output, reflected=False):
    folder = output / label
    folder.mkdir(parents=True, exist_ok=False)
    project.save(folder / "project.json")
    native = deck(project)
    if reflected:
        mirror = replace(
            project,
            layers=project.layers[::-1],
            left_contact=project.right_contact,
            right_contact=project.left_contact,
        )
        native = set_field(deck(mirror), "voltage V applied to", "-1")
        native = set_field(native, "illuminated from", "right")
        native = re.sub(
            r"(?ms)^absorptionmodel pure A material .*?(?=^srhrecombination)",
            "absorptionmodel pure A material (y=0) : from file\n"
            "absorptionfile pure A material (y=0) : benchmark.abs\n"
            "absorption pure B material (y=1), model : from file\n"
            "absorption pure B material (y=1), file : benchmark.abs\n\n",
            native,
        )
    width = sum(l.width_um for l in project.layers)
    # Both sides use the same alpha for this homojunction experiment.
    wave, photons = project.spectrum[0] if project.spectrum else (650.0, 0.0)
    alpha = project.layers[0].alpha if HC / (Q * wave) >= project.layers[0].eg else 0.0
    x = np.linspace(0, width, 801)
    gen = photons * alpha * np.exp(-alpha * x * 1e-4) * 1e6
    if reflected:
        gen = gen[::-1]
    upper = {"CdTe": 1.1, "Perovskite": 1.25, "CIGS": 0.9}.get(project.name, 0.78)
    script = """// SCAPS script
set quitscript.quitSCAPS
set script_display_mode.fully_suppressed
load definitionfile model.def
clear actions
action workingpoint.temperature 300
action workingpoint.voltage 0
action workingpoint.frequency 100000
"""
    script += (
        "action light\naction generationfile input.gen\naction generationfromfile.attenuation 100\n"
        if photons
        else "action dark\n"
    )
    actions = {
        "iv": f"""action iv.doiv
action iv.startV 0
action iv.stopV {upper}
action iv.points 40
action iv.continueafterVoc
""",
        "cv": """action cv.docv
action cv.startV -0.2
action cv.stopV 0.4
action cv.points 7
""",
        "cf": """action cf.docf
action cf.startf 1000
action cf.stopf 1000000
action cf.points.per.decade 2
""",
    }
    scripts = {
        key: script + action + f"calculate singleshot\nsave results.{key} case.{key}\n"
        for key, action in actions.items()
    }
    scripts["profile"] = (
        script
        + ("calculate short_circuit_only\n" if photons else "calculate equilibrium_only\n")
        + "save results.eb case.eb\nsave results.genrec case.gr\n"
    )
    if reflected:
        scripts = {k: scripts[k] for k in ("cv", "cf")}
        dark_probe = script.split("action workingpoint.frequency")[0] + "action dark\n"
        scripts["qe"] = (
            dark_probe
            + "action qe.doqe\naction qe.startlambda 400\naction qe.stoplambda 1300\n"
            "action qe.points 19\ncalculate singleshot\nsave results.qe case.qe\n"
        )
    with tempfile.TemporaryDirectory(prefix="helioloop_ref_") as tmp:
        base = Path(tmp)
        for f in exe.parent.iterdir():
            if f.is_file() and (
                f == exe or f.suffix.lower() in (".uir", ".dll", ".txt")
            ):
                shutil.copy2(f, base / f.name)
        for sub in (
            "def",
            "script",
            "results",
            "generation",
            "spectrum",
            "absorption",
            "filter",
            "grading",
            "materials",
            "occupation",
            "optcapt",
            "scaling",
            "measurements",
        ):
            if sub != "results" and (exe.parent / sub).is_dir():
                shutil.copytree(exe.parent / sub, base / sub)
            else:
                (base / sub).mkdir()
        (base / "def/model.def").write_text(native, encoding="latin1")
        if reflected:
            edge = HC / (Q * project.layers[0].eg)
            np.savetxt(
                base / "absorption/benchmark.abs",
                [
                    [200, project.layers[0].alpha * 100],
                    [edge - 0.01, project.layers[0].alpha * 100],
                    [edge + 0.01, 0],
                    [2000, 0],
                ],
                header="wavelength [nm]\talpha [1/m]",
                comments="/",
                delimiter="\t",
                fmt="%.10g",
            )
        np.savetxt(
            base / "generation/input.gen",
            np.c_[x, gen],
            fmt=["%.11f", "%.9E"],
            delimiter="\t",
            header="HelioLoop monochromatic generation\nx (um)\tGeh (#/m3.s)",
            comments="> ",
        )
        for key, body in scripts.items():
            (base / "script/run.script").write_text(
                body + "set quitscript.quitSCAPS\n", encoding="ascii"
            )
            result = subprocess.run(
                [str(base / exe.name), "run.script"],
                cwd=base,
                timeout=180,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            for path in (base / "results").glob("case.*"):
                shutil.copyfile(path, folder / path.name)
            if result.returncode not in (0, 6):
                raise RuntimeError(f"{label}/{key}: native exit {result.returncode}")
        for path in (base / "results").glob("case.*"):
            shutil.copyfile(path, folder / path.name)
        required = ("cv", "cf", "qe") if reflected else ("iv", "cv", "cf", "eb", "gr")
        if not all(
            (folder / f"case.{key}").is_file() for key in required
        ) or result.returncode not in (0, 6):
            raise RuntimeError(
                f"{label}: missing native curve or exit {result.returncode}"
            )
    (folder / "provenance.json").write_text(
        json.dumps(
            {
                "deck_sha256": hashlib.sha256(native.encode("latin1")).hexdigest(),
                "scripts": scripts,
                "reflected": reflected,
                "exit": result.returncode,
            },
            indent=2,
        )
    )
    print(label, "completed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--case", action="append")
    parser.add_argument("--reflected", action="store_true")
    args = parser.parse_args()
    for name, model in cases():
        if not args.case or name in args.case:
            run_case(
                args.exe.resolve(), name, model, args.output.resolve(), args.reflected
            )

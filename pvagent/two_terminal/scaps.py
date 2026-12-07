"""Prepare independent native SCAPS runs with external, depth-resolved generation."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import numpy as np

from ..physics import digest, operating_points, write_curve
from .reference import REF, layers, numeric_pairs

# Unit conversions from native SCAPS .material (cm) to .def (SI).
CONVERSION = {"v_th_n": 0.01, "v_th_p": 0.01, "eps": 1, "chi": 1, "Eg": 1,
              "Nc": 1e6, "Nv": 1e6, "mu_n": 1e-4, "mu_p": 1e-4,
              "Na(uniform)": 1e6, "Nd(uniform)": 1e6, "Nt(uniform)": 1e6,
              "K_rad": 1e-6, "c_n_auger": 1e-12, "c_p_auger": 1e-12}


def field(text, key):
    m = re.search(r"^"+re.escape(key)+r"\s*:\s*(.+)$", text, re.M)
    if not m:
        raise ValueError(f"Missing deck parameter {key}")
    return m[1]


def replace(text, key, value):
    text, count = re.subn(r"^"+re.escape(key)+r"\s*:.*$", lambda m: f"{key} : {value}", text, flags=re.M)
    if count != 1:
        raise ValueError(f"Ambiguous deck parameter {key}")
    return text


def render_deck(cell, p, thickness):
    w = layers(p, thickness)
    deck = (REF/"Silicon Bottom subcell.def").read_text("latin1")
    prefix, rest = deck.split("\nlayer\n", 1)
    blocks, contact = rest.split("\nfront contact\n", 1)
    source = blocks.split("\nlayer\n")
    if cell == "bottom":
        source[1] = replace(source[1], "d", f"{w['Si_base']*1e-9:.12e} [m]")
        return prefix+"\nlayer\n"+"\nlayer\n".join(source)+"\nfront contact\n"+contact
    template, interface = source[0].split("\ninterface properties\n")
    new = []
    for name in ("FTO", "TiO2", "CsSnBr3", "rGO"):
        material = (REF/f"Parameters {name}.material").read_text("latin1")
        block = replace(template, "name", name)
        block = replace(block, "d", f"{w[name]*1e-9:.12e} [m]")
        for key, scale in CONVERSION.items():
            native = field(material, key).split()
            converted = native[:]
            for idx in (0, 1, 5, 6):
                converted[idx] = f"{float(native[idx])*scale:.9e}"
            converted[-1] = field(template, key).split()[-1]
            block = replace(block, key, "\t".join(converted))
        for key in ("sigma_n", "sigma_p"):
            block = replace(block, key, f"{float(field(material, key).split()[0])*1e-4:.9e} [m^2]")
        for key in ("energy distribution", "Et", "Ekar", "Reference for defect energy"):
            block = replace(block, key, field(material, key))
        for key in ("Nleft", "Nright"):
            block = replace(block, key, f"{float(field(block, 'Nt(uniform)').split()[0]):.9e} [/m^3]")
        # Optical generation is supplied exclusively by the external TMM profile.
        if name != "rGO":
            inter = replace(interface, "interfacename", name+" / next")
            if name == "FTO":
                inter = inter.split("\ninterface recombination\n")[0]
            else:
                for key in ("sigma_nleft", "sigma_nright", "sigma_pleft", "sigma_pright"):
                    inter = replace(inter, key, "1e-23 [m^2]")
                inter = replace(inter, "N", "1e17 [/m^2]")
                inter = replace(inter, "Et", "0.85 [eV]")
                inter = replace(inter, "energy distribution", "gauss")
            block += "\ninterface properties\n"+inter
        new.append(block)
    contact = replace(contact, "Rs [Ohm.m2]", "1.5e-5")
    return prefix+"\nlayer\n"+"\nlayer\n".join(new)+"\nfront contact\n"+contact


def silicon_p_side_left(deck):
    """Reflect the locked, spatially uniform January silicon layers into solver x."""
    prefix, rest = deck.split("\nback contact\n")
    left, rest = rest.split("\nlayer\n", 1)
    blocks, rest = rest.split("\nfront contact\n")
    right, settings = rest.split("\nworking point\n")
    emitter, base, bsf = blocks.split("\nlayer\n")
    emitter, emitter_base = emitter.split("\ninterface properties\n")
    base, base_bsf = base.split("\ninterface properties\n")
    # The pinned interfaces are left/right symmetric, with defect energy
    # referenced to the highest Ev. Their physical neighbors stay together.
    mirrored = [bsf + "\ninterface properties\n" + base_bsf,
                base + "\ninterface properties\n" + emitter_base, emitter]
    settings = replace(settings, "voltage V applied to", "-1 (+1: right contact; -1: left contact)")
    return (prefix + "\nback contact\n" + right + "\nlayer\n" + "\nlayer\n".join(mirrored)
            + "\nfront contact\n" + left + "\nworking point\n" + settings)


def terminal_curve(folder):
    from pyscaps.iv import import_iv_data
    curves = []
    for name in ("reverse", "forward"):
        # SCAPS exports the session history. pyscaps reads the first table in
        # a file, so give it just the last native table from this sweep.
        raw = (folder/(name+".iv")).read_text("latin1")
        headers = list(re.finditer(r"\n\n +v\(V\)\s+jtot\(mA/cm2\)", raw))
        if not headers:
            raise ValueError(f"No native J-V table in {name}")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"last.iv"
            path.write_text(raw[headers[-1].start():], encoding="latin1")
            frame = import_iv_data(path, remove_header_units=False)
        curves.append(np.c_[frame.index.to_numpy(float), -frame["jtot(mA/cm2)"].to_numpy()])
    if curves[0][:,0].min() >= 0 or curves[1][:,0].max() <= 0:
        raise ValueError("Missing native reverse or forward sweep")
    joined = np.vstack(curves)
    v, idx = np.unique(joined[:, 0], return_index=True)
    j = joined[idx, 1]
    # Device sign convention: positive output current lowers terminal voltage.
    rs = float(field((folder/"device.def").read_text("latin1"), "Rs [Ohm.m2]").split()[0])
    return v-j*10*rs, j


def native(cell, p, thickness, generation, installation, folder, limiting_cell):
    exe = Path(installation).resolve()
    if os.name != "nt" or not exe.is_file() or exe.name.lower() != "scaps3312.exe":
        raise ValueError("SCAPS requires an installed Windows scaps3312.exe")
    deck = render_deck(cell, p, thickness)
    shutil.copyfile(generation, folder/"coupled.gen")
    mirrored = cell == limiting_cell == "bottom"
    gen_name = "coupled.gen"
    if mirrored:
        # The SCAPS manual §5.4 recommends p on the solver's left for stability.
        # Mirror the external generation once into that coordinate system.
        deck = silicon_p_side_left(deck)
        gen_name = "solver.gen"
        z, g = numeric_pairs(generation).T
        np.savetxt(folder/gen_name, np.c_[z[-1]-z[::-1], g[::-1]], fmt=["%.11f", "%.9E"],
                   delimiter="\t", header="Mirrored TMM generation\nx (um)\tGeh (#/m3.s)", comments="> ")
    (folder/"device.def").write_text(replace(deck,"Series resistance","0"), encoding="latin1")
    upper = 1.21 if cell == "top" else 0.72
    # Only the limiting junction needs to absorb the partner's forward voltage
    # near terminal short circuit. Series assembly still checks actual coverage.
    reverse_limit = {"top": -0.73, "bottom": -1.22}[cell] if cell == limiting_cell else -0.10
    script = f"""// SCAPS script
set quitscript.quitSCAPS
set script_display_mode.fully_suppressed
load definitionfile device.def
clear actions
action light
action workingpoint.temperature 300
action generationfile {gen_name}
action generationfromfile.attenuation 100
action iv.doiv
action iv.startV 0
action iv.stopV {upper}
action iv.points 81
action iv.stopafterVoc
calculate singleshot
save results.iv forward.iv
save results.SCAPSgenerationfile applied.gen
action iv.startV {reverse_limit}
action iv.stopV 0
action iv.points {123 if mirrored else 51}
action iv.continueafterVoc
calculate singleshot
save results.iv reverse.iv
set quitscript.quitSCAPS
"""
    (folder/"run.script").write_text(script, encoding="ascii")
    with tempfile.TemporaryDirectory(prefix="helioloop_2t_") as tmp:
        base = Path(tmp)
        for f in exe.parent.iterdir():
            if f.is_file() and (f == exe or f.suffix.lower() in {".uir", ".dll", ".txt"}):
                shutil.copy2(f, base/f.name)
        for name in ("def","script","results","spectrum","absorption","filter","generation",
                     "grading","materials","occupation","optcapt","scaling","measurements"):
            path = exe.parent/name
            if path.is_dir() and name != "results":
                shutil.copytree(path, base/name)
            else:
                (base/name).mkdir()
        for sub, name in [("def","device.def"), ("script","run.script"), ("generation",gen_name)]:
            shutil.copyfile(folder/name, base/sub/name)
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = 0
        exports = {"forward.iv":"results", "reverse.iv":"results", "applied.gen":"generation"}
        # Even if a sweep times out, keep any completed native exports. A
        # validation verdict still needs both complete sweeps and generation.
        for name, sub in exports.items():
            path = base/sub/name
            if path.exists():
                path.unlink()  # remove only staged copies of prior exports
        try:
            process = subprocess.run([str(base/exe.name), "run.script"], cwd=base, timeout=180,
                                     startupinfo=startup)
        finally:
            for name, sub in exports.items():
                if (base/sub/name).is_file():
                    shutil.copyfile(base/sub/name, folder/name)
        for name in exports:
            if not (folder/name).is_file():
                raise ValueError(f"Missing native SCAPS export {name}, exit={process.returncode}")
        if process.returncode not in (0, 6):
            raise RuntimeError(f"SCAPS returned {process.returncode}")
    # Verify the actual generation on SCAPS' electrical mesh against the requested
    # profile. Detect ignored script commands, mirrored illumination and wrong units.
    z, g = numeric_pairs(folder/gen_name).T
    x, applied = numeric_pairs(folder/"applied.gen").T
    expected = np.interp(x, z, g)
    ratio = np.trapz(abs(applied-expected), x)/np.trapz(expected, x)
    if (abs(x[-1]-z[-1]) > max(1e-5, z[-1]*1e-4) or not np.isfinite(ratio) or ratio > 0.025):
        raise ValueError(f"Native SCAPS generation/geometry differs from TMM ({ratio:g})")
    iv = folder/"forward.iv"
    raw = iv.read_text("latin1")
    if not re.search(r"Temperature\s+300(?:\.0*)?\s+K", raw):
        raise ValueError("Unexpected SCAPS temperature")
    v, j = terminal_curve(folder)
    write_curve(folder, v, j)
    return {"metrics": operating_points(v, j), "generation_profile_relative_L1": float(ratio),
            "engine_files_sha256": {f.name: digest(f) for f in (exe, exe.parent/"Scapsdll.dll")},
            "process_exit_code": process.returncode, "solver_x_from": "silicon_rear" if mirrored else "illuminated_edge"}


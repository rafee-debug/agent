"""Read external optical inputs and layer stacks with explicit unit conversion."""

import csv
from dataclasses import fields
import json
from pathlib import Path
import numpy as np
from .model import Layer, Project, Trap
from .engine import HC


def read_generation(path):
    """SCAPS .gen ASCII, x in µm and G in m^-3 s^-1. Project checks the depth span."""
    rows = []
    for number, line in enumerate(Path(path).read_text("latin1").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith((">", "/", "#")):
            continue
        parts = line.split()
        if len(parts) != 2:
            raise ValueError(f"Generation line {number} requires x and G")
        x, g = map(float, parts)
        rows.append((x, g * 1e-6))
    if len(rows) < 2:
        raise ValueError("Generation profile requires at least two data points")
    return tuple(rows)


def read_layers(path):
    """CSV with a header using Layer field names. Object-valued cells contain JSON."""
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"name", "width_um", "doping"} <= set(reader.fieldnames or ()):
            raise ValueError("Layer CSV must include name, width_um and doping")
        if set(reader.fieldnames) - {key.name for key in fields(Layer)}:
            raise ValueError("Layer CSV contains an unknown field")
        layers = []
        for row in reader:
            data = {k: v for k, v in row.items() if v is not None and v.strip()}
            for key in data.keys() - {"name", "traps", "absorption_table"}:
                data[key] = float(data[key])
            if "traps" in data:
                data["traps"] = tuple(Trap(**t) for t in json.loads(data["traps"]))
            if "absorption_table" in data:
                data["absorption_table"] = tuple(
                    map(tuple, json.loads(data["absorption_table"]))
                )
            layers.append(Layer(**data))
    return Project(Path(path).stem, tuple(layers))


def read_irradiance(path):
    """CSV with wavelength_nm,irradiance_W_m2_nm. Trapezoidal nodal weights."""
    data = np.genfromtxt(path, delimiter=",", names=True, encoding="utf-8-sig")
    wl = np.atleast_1d(data["wavelength_nm"])
    power = np.atleast_1d(data["irradiance_W_m2_nm"])
    spacing = np.diff(wl)
    if (
        len(wl) < 2
        or np.any(spacing <= 0)
        or np.min(wl) <= 0
        or np.min(power) < 0
        or not np.all(np.isfinite(wl + power))
    ):
        raise ValueError(
            "Supply increasing positive wavelengths and finite nonnegative irradiance"
        )
    weights = (np.r_[0.0, spacing] + np.r_[spacing, 0.0]) / 2
    return tuple(zip(wl, power * weights * wl / (1e4 * HC)))

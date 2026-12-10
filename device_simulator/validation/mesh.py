"""Recompute mesh dependence at short circuit and at 0.78 V on the silicon control."""

import csv
from dataclasses import replace
from pathlib import Path
import numpy as np
from helioloop_device import Device, Project

HERE = Path(__file__).resolve().parent


def main():
    p = Project.load(HERE / "data/silicon/project.json")
    d0 = Device(p)
    native = np.load(HERE / "data/silicon/native.npz")["iv"]
    with (HERE / "mesh.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "cells_per_layer",
                "voltage_V",
                "J_A_cm2",
                "scaps_A_cm2",
                "spread_A_cm2",
                "gauss_error_C_cm2",
            ]
        )
        for count in (10, 20, 40, 80, 160):
            d = Device(replace(p, cells_per_layer=count))
            s = d.equilibrium()
            for v in (0.0, 0.4, 0.78):
                s = d.solve(v, 1, s)
                n, h, *_ = d.fields(s.variables)
                u = s.variables.reshape(-1, 3)[:, 0]
                flux = d.flux_factor * np.diff(u)
                imbalance = (
                    flux[-1]
                    - flux[0]
                    + 1.602176634e-19 * ((h - n + d.doping) @ d.width)
                )
                ref = np.interp(v, native[:, 0], native[:, 1]) * 1e-3
                w.writerow(
                    [count, v, d.terminal(s)[1], ref, np.ptp(d.currents(s)), imbalance]
                )


if __name__ == "__main__":
    main()

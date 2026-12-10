"""Compare the independent NIST Sesame tutorial 2 J-V sweep with this solver."""

from pathlib import Path
import numpy as np
from helioloop_device import Device, Layer, Trap, Project, sweep, save_table, metrics

HERE = Path(__file__).resolve().parent


def project():
    cds = Layer(
        "CdS",
        0.025,
        1e17,
        eg=2.4,
        chi=4.0,
        eps=10.0,
        nc=2.2e18,
        nv=1.8e19,
        mu_n=100.0,
        mu_p=25.0,
        traps=(Trap(1e-8, 1e-13),),
        alpha=2.3e4,
    )
    cdte = Layer(
        "CdTe",
        4.0,
        -1e15,
        eg=1.5,
        chi=3.9,
        eps=9.4,
        nc=8e17,
        nv=1.8e19,
        mu_n=320.0,
        mu_p=40.0,
        traps=(Trap(5e-9, 5e-9),),
        alpha=2.3e4,
    )
    x = np.linspace(0, 4.025, 501)
    profile = tuple(zip(x, 2.3e21 * np.exp(-2.3 * x)))
    return Project(
        "NIST Sesame tutorial 2 · CdS / CdTe",
        (cds, cdte),
        spectrum=(),
        generation_profile=profile,
        mesh_grading=2.0,
        cells_per_layer=80,
        left_contact=(1.16e7, 1.16e7),
        right_contact=(1.16e7, 1.16e7),
        right_work_function=5.0,
    )


def compare():
    inp = np.loadtxt(HERE / "sesame_tutorial_reference.csv", delimiter=",", skiprows=1)
    inp[:, 1] *= -1  # tutorial reports generated current as positive at short circuit
    d = Device(project())
    curve, _ = sweep(d, inp[:, 0])
    save_table(
        HERE / "sesame_tutorial_comparison.csv",
        dict(voltage_V=curve[:, 0], python_A_cm2=curve[:, 1], sesame_A_cm2=inp[:, 1]),
    )
    for data in (curve, inp):
        print(metrics(data, 0.0))
    print("RMS A/cm2", np.mean((curve[:, 1] - inp[:, 1]) ** 2) ** 0.5)


if __name__ == "__main__":
    compare()

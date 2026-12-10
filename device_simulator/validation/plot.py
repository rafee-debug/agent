"""Render the reference comparisons from the versioned CSVs."""

from pathlib import Path
import numpy as np
from matplotlib.figure import Figure

HERE = Path(__file__).resolve().parent


def main():
    figure = Figure(figsize=(10.5, 7.2), layout="constrained")
    axes = figure.subplots(2, 2)
    colors = ["#177152", "#2f71a6", "#a35527", "#815996"]
    for name, color in zip(("silicon", "cdte", "cigs", "perovskite"), colors):
        v, j, ref = np.loadtxt(
            HERE / "data" / name / "jv.csv", delimiter=",", skiprows=1
        ).T
        visible = ref < 0.015
        axes[0, 0].plot(v[visible], j[visible] * 1000, color=color, label=name.title())
        axes[0, 0].scatter(
            v[visible][::3],
            ref[visible][::3] * 1000,
            facecolors="none",
            edgecolors=color,
            s=17,
        )
        wl, q, qr = np.loadtxt(
            HERE / "data" / name / "qe.csv", delimiter=",", skiprows=1
        ).T
        axes[0, 1].plot(wl, q, color=color)
        axes[0, 1].scatter(wl[::2], qr[::2], facecolors="none", edgecolors=color, s=18)
    cv = np.loadtxt(HERE / "data/silicon/cv.csv", delimiter=",", skiprows=1)
    cv2 = np.loadtxt(HERE / "data/silicon/reflected_cv.csv", delimiter=",", skiprows=1)
    ax = axes[1, 0]
    ax.plot(cv[:, 0], cv[:, 1], color=colors[0], label="HelioLoop")
    ax.scatter(
        cv[:, 0], cv[:, 2], marker="x", color="#8f6558", label="SCAPS · n on left"
    )
    ax.scatter(
        cv2[:, 0],
        cv2[:, 2],
        facecolors="none",
        edgecolors=colors[1],
        label="SCAPS · p on left",
    )
    ax.legend(fontsize=8)
    data = np.loadtxt(
        HERE / "sesame_tutorial_comparison.csv", delimiter=",", skiprows=1
    )
    axes[1, 1].plot(data[:, 0], data[:, 1] * 1e3, color=colors[0], label="HelioLoop")
    axes[1, 1].scatter(
        data[:, 0],
        data[:, 2] * 1e3,
        facecolors="none",
        edgecolors=colors[1],
        s=18,
        label="Sesame",
    )
    axes[1, 1].legend(fontsize=8)
    for ax, (title, x, y) in zip(
        axes.flat,
        [
            (
                "Illuminated J–V near the power quadrant",
                "Terminal voltage (V)",
                "Current density (mA/cm²)",
            ),
            (
                "Dark-bias external quantum efficiency",
                "Wavelength (nm)",
                "EQE (electrons/photon)",
            ),
            (
                "Silicon capacitance at 100 kHz",
                "Terminal voltage (V)",
                "Capacitance (nF/cm²)",
            ),
            (
                "NIST CdS/CdTe tutorial",
                "Terminal voltage (V)",
                "Current density (mA/cm²)",
            ),
        ],
    ):
        ax.set(title=title, xlabel=x, ylabel=y)
        ax.grid(alpha=0.2)
    axes[0, 0].legend(fontsize=8)
    figure.suptitle(
        "HelioLoop Device Simulator  |  Numerical reference comparisons", fontsize=16
    )
    figure.savefig(HERE / "reference-comparisons.png", dpi=160)
    figure.savefig(HERE / "reference-comparisons.pdf")


if __name__ == "__main__":
    main()

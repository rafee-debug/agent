"""Non-interactive PNG and SVG plots of the archived samples."""
import csv
from itertools import groupby

import numpy as np


def figures(root, runs, target):
    from matplotlib import colormaps, rc_context
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D

    folder = root / "figures"
    folder.mkdir()
    labels = {r["call"]: (r["case"] or f'{r["rs_ohm_cm2"]:g} Ω·cm²') for r in runs}
    designs = list(dict.fromkeys(labels.values()))
    colors = {name: colormaps["viridis"](0.22 + 0.58*i/max(1, len(designs)-1))
              for i, name in enumerate(designs)}
    markers = {"solcore": "o", "helioloop_device": "s"}
    legend = [Line2D([], [], color="#243d56", marker=marker, linestyle="none", label=engine)
              for engine, marker in markers.items()]
    if len(designs) <= 6 and max(map(len, designs)) <= 20:
        legend += [Line2D([], [], color=color, lw=3, label=name) for name, color in colors.items()]

    def panel(title, count=2):
        fig = Figure(figsize=(12 if count == 2 else 8, 5.4), layout="constrained")
        fig.suptitle(title, fontsize=16, weight="bold", color="#16374c")
        axes = fig.subplots(1, count, squeeze=False)[0]
        for ax in axes:
            ax.grid(color="#dfe7eb", linewidth=0.7)
            ax.set_axisbelow(True)
        return fig, axes

    def save(fig, name):
        fig.savefig(folder / (name + ".png"), dpi=160, bbox_inches="tight")
        fig.savefig(folder / (name + ".svg"), metadata={"Date": None}, bbox_inches="tight")
        fig.clear()

    with rc_context({"axes.spines.top": False, "axes.spines.right": False, "axes.labelpad": 8,
                     "svg.hashsalt": "pvagent", "path.simplify": False}):
        for full, filename, title in [
                (False, "01-operating-range", "Operating range"),
                (True, "02-full-sweeps", "Complete voltage sweeps")]:
            fig, axes = panel(title)
            for run in runs:
                v, j = np.loadtxt(root / run["curve"], delimiter=",", skiprows=1).T
                device = run["engine"] == "helioloop_device"
                for ax, y in zip(axes, (j, v*j)):
                    ax.plot(v, y, color=colors[labels[run["call"]]], linewidth=1.0 if device else 2,
                            marker="s" if device else "o", markerfacecolor="white" if device else None,
                            markevery=max(1, len(v)//36), markersize=4 if device else 2)
            for ax, unit in zip(axes, ("Delivered current density (mA/cm²)", "Delivered power (mW/cm²)")):
                ax.set(xlabel="Terminal voltage (V)", ylabel=unit)
                if not full:
                    ax.set_xlim(0, 1.03*max(r["voc_V"] for r in runs))
                    ax.set_ylim(0, 1.1*max(line.get_ydata()[line.get_xdata() >= 0].max() for line in ax.lines))
            axes[0].legend(handles=legend, loc="upper left", bbox_to_anchor=(0, -0.15), ncol=2, frameon=False)
            save(fig, filename)

        fig, (eff, peak) = panel("Screening measurements")
        eff.axhline(target, linestyle="--", color="#a53f1e", label=f"Target {target:g}%")
        for run in runs:
            style = dict(marker=markers[run["engine"]], color=colors[labels[run["call"]]], s=55)
            eff.scatter(run["call"], run["pce_pct"], **style)
            peak.scatter(run["vmpp_V"], run["jmpp_mA_cm2"], **style)
        eff.set(xlabel="Journal call number", ylabel="PCE (%)")
        if len(runs) <= 12:
            eff.set_xticks([r["call"] for r in runs])
        peak.set(xlabel="Voltage at maximum power (V)", ylabel="Current density at maximum power (mA/cm²)")
        eff.legend(handles=[*legend, eff.lines[0]], loc="upper left", bbox_to_anchor=(0, -0.15),
                   ncol=2, frameon=False)
        save(fig, "03-screening")

        generation = root / "tables/device_generation.csv"
        if generation.exists():
            fig, (ax,) = panel("Optical generation profiles", 1)
            with generation.open(encoding="utf-8", newline="") as stream:
                for call, samples in groupby(csv.DictReader(stream), key=lambda r: int(r["call"])):
                    x, y = zip(*[(float(s["depth_um"]), float(s["generation_cm3_s"])) for s in samples])
                    ax.plot(x, y, color=colors[labels[call]], label=f"Call {call} · {labels[call]}",
                            linestyle="--" if len(ax.lines) % 2 else "-")
            ax.set(xlabel="Depth (µm)", ylabel="Generation rate (cm⁻³ s⁻¹)")
            if len(ax.lines) <= 8:
                ax.legend(frameon=False)
            save(fig, "04-generation")

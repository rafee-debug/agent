"""Render the J-V and power curves from a completed contact-loss run."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D


def render(folder, output):
    result = json.loads((folder/"result.json").read_bytes())
    if result["status"] != "TARGET_MET":
        raise ValueError("Plot requires a completed contact-loss campaign")
    selected = result["accepted_designs"][0]
    rows = [r for r in result["measurements"] if r["rs"] in (3.67, selected)]
    colors = {3.67: "#45556b", selected: "#007b73"}
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 4.6))
    for row in rows:
        v, j = np.loadtxt(folder/row["curve"], delimiter=",", skiprows=1).T
        keep = (v >= 0) & (v <= .722)
        v,j = v[keep],j[keep]
        color = colors[row["rs"]]
        for ax, y in zip(axes, (j,v*j)):
            if row["engine"] == "solcore":
                ax.plot(v, y, color=color, lw=2)
            else:
                ax.plot(v[::4], y[::4], "o", ms=3.4, mfc="white", mec=color, mew=0.95)
        if row["engine"] == "solcore":
            axes[1].scatter(row["vmpp_V"], row["pce_pct"], color=color, s=32, zorder=4)
    axes[0].set(ylabel="Delivered current density (mA/cm²)", ylim=(-3,25), title="Current–voltage response")
    axes[1].set(ylabel="Delivered power (mW/cm²)", ylim=(0,11.5), title="Power at the terminals")
    axes[1].axhline(result["target_pct"],ls="--",lw=1,color="#924a10")
    axes[1].text(.015, result["target_pct"]+.15, "10.00% target at one sun",color="#924a10",fontsize=8.5)
    for ax in axes:
        ax.set(xlabel="Terminal voltage (V)", xlim=(0,.72))
        ax.title.set_fontsize(13)
        ax.grid(axis="y", alpha=.19)
        ax.spines[["top","right"]].set_visible(False)
        ax.tick_params(length=3)
    fig.legend(handles=[Line2D([],[],color=v,lw=3,label=f"{r:.2f} Ω·cm²") for r,v in colors.items()]
               +[Line2D([],[],color="#202b36",lw=2,label="Solcore"),
                 Line2D([],[],ls="none",marker="o",ms=4,mfc="white",mec="#202b36",label="SCAPS-1D")],
               loc="lower center", ncol=4, frameon=False)
    fig.suptitle("Series resistance in the mixed Sn–Pb perovskite model", fontsize=16, y=.97)
    fig.subplots_adjust(top=.80, bottom=.22, left=.08, right=.98, wspace=.25)
    fig.savefig(output, dpi=180, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run_directory",type=Path)
    p.add_argument("png",type=Path)
    a = p.parse_args()
    render(a.run_directory, a.png)


"""Plot published and simulated two-terminal data from a verified run directory."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from pvagent.journal import Journal
from pvagent.two_terminal.__main__ import replay
from pvagent.two_terminal.reference import REF, numeric_pairs, protocol
from pvagent.two_terminal.electrical import reference_subcells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    j = Journal(args.run_dir)
    p = protocol()
    try:
        replay(j, p, final=True)
        report = json.loads((j.root/"result.json").read_bytes())
    finally:
        j.db.close()
    rows = report["measurements"]
    reference = numeric_pairs(REF/"JV_tandem_interpolated.txt")[::-1]
    observed = reference_subcells()
    fig, (ax, bar) = plt.subplots(1, 2, figsize=(10, 4.2), gridspec_kw={"width_ratios":[1.4,1]})
    ax.plot(*reference.T, color="#26384e", lw=2, marker=".", label="Published tandem")
    colors = {"solcore":"#117c80","scaps":"#b64e26"}
    labels = {"solcore":"Solcore","scaps":"SCAPS-1D"}
    for engine in colors:
        row = next(r for r in rows if r["tool"]=="series" and r["engine"]==engine and
                   r["thickness_nm"]==p["top_absorber_nm"])
        v, current = np.loadtxt(j.root/row["folder"]/"curve.csv", delimiter=",", skiprows=1).T
        ax.plot(v, current, color=colors[engine], lw=2, label=labels[engine])
    ax.set(xlim=(0,2), ylim=(0,25), xlabel="Terminal voltage (V)", ylabel="Delivered current density (mA/cm²)",
           title="Two-terminal J–V")
    ax.legend(frameon=False)
    positions = np.arange(2)
    bar.bar(positions-.25, [observed[c]["jsc_mA_cm2"] for c in ("top","bottom")], width=.25,
            label="Published", color="#26384e")
    for i, engine in enumerate(colors):
        currents = [next(r["jsc_mA_cm2"] for r in rows if r["tool"]==engine and
                         r["thickness_nm"]==p["top_absorber_nm"] and r["cell"]==c) for c in ("top","bottom")]
        bar.bar(positions+i*.25, currents, width=.25, label=labels[engine], color=colors[engine])
    bar.set(xticks=positions, xticklabels=["CsSnBr₃ top","Silicon bottom"], ylim=(0,25),
            ylabel="Short-circuit current (mA/cm²)", title="Subcell current under coupled illumination")
    for a in (ax,bar):
        a.spines[["top","right"]].set_visible(False)
        a.grid(axis="y",alpha=.18)
        a.set_axisbelow(True)
    fig.suptitle("Computational candidate screening · Published reference reproduction", fontsize=13)
    fig.tight_layout()
    fig.savefig(j.root/"tandem-comparison.png", dpi=170)
    plt.close(fig)


if __name__=="__main__":
    main()


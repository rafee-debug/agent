import argparse
import json
from pathlib import Path
import numpy as np
from . import Project, Device, silicon, sweep, metrics, save_table


def main():
    ap = argparse.ArgumentParser(
        description="HelioLoop one-dimensional device simulator"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("desktop")
    sub.add_parser("example").add_argument("path", type=Path)
    converter = sub.add_parser(
        "import-def", help="Import a uniform SCAPS electrical stack as a dark project"
    )
    converter.add_argument("definition", type=Path)
    converter.add_argument("output", type=Path)
    converter.add_argument("--temperature", type=float, default=300.0)
    run = sub.add_parser("run")
    run.add_argument("project", type=Path)
    run.add_argument("output", type=Path)
    run.add_argument("--start", type=float, default=0.0)
    run.add_argument("--end", type=float, default=0.62)
    run.add_argument("--points", type=int, default=41)
    run.add_argument("--light", type=float, default=1.0)
    run.add_argument("--profile-bias", type=float, default=0.0)
    args = ap.parse_args()
    if args.cmd == "desktop":
        from .desktop import main as desktop

        return desktop()
    if args.cmd == "example":
        return silicon().save(args.path)
    if args.cmd == "import-def":
        from .scaps_input import read_scaps_electrical

        return read_scaps_electrical(args.definition, args.temperature).save(
            args.output
        )
    if args.points < 2 or args.end == args.start:
        ap.error("Supply at least two distinct bias points")
    p = Project.load(args.project)
    d = Device(p)
    curve, states = sweep(d, np.linspace(args.start, args.end, args.points), args.light)
    state = d.solve(
        args.profile_bias,
        args.light,
        min(states, key=lambda s: abs(s.internal_v - args.profile_bias)),
    )
    args.output.mkdir(parents=True, exist_ok=False)
    save_table(
        args.output / "jv.csv", dict(terminal_V=curve[:, 0], J_A_cm2=curve[:, 1])
    )
    for filename, table in zip(("nodes.csv", "faces.csv"), d.profile(state)):
        save_table(args.output / filename, table)
    try:
        result = metrics(curve, d.incident * args.light)
    except ValueError as e:
        result = {"operating_points_unavailable": str(e)}
    report = {
        "metrics": result,
        "incident_W_cm2": d.incident * args.light,
        "profile_internal_V": state.internal_v,
        "worst_current_spread_A_cm2": max(float(np.ptp(d.currents(s))) for s in states),
    }
    (args.output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    p.save(args.output / "project.json")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

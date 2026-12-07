"""Run or replay HelioLoop's locked two-terminal computational screening campaign."""
import argparse
import importlib.metadata as md
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

from filelock import FileLock
import numpy as np

from ..journal import Journal
from ..physics import ROOT, digest, operating_points
from .campaign import (ENGINES, admissible, assessment, assemble, report, retrieve,
                       run, series_output, status)
from .reference import LOCK, protocol


def manifest():
    sources = sorted((ROOT/"pvagent").rglob("*.py")) + [LOCK, ROOT/"requirements.lock"]
    return {"inputs": {p.relative_to(ROOT).as_posix(): digest(p) for p in sources},
            "python": sys.version, "packages": {d.metadata["Name"]: d.version for d in md.distributions()}}


def replay(j, p, final=False):
    head = j.verify()
    rows, calls = [], {}
    last_status = last_decision = None
    for n, _, kind, body, *_ in j.events():
        if kind == "manifest" and body["inputs"] != manifest()["inputs"]:
            raise ValueError("Tandem implementation or protocol changed")
        if kind == "decision":
            legal = admissible(p, rows)
            if not all(a in legal for a in body["menu"].values()) or body["menu"].get(body["selected"]) != body["action"]:
                raise ValueError("Invalid recorded planner decision")
            last_decision = body["action"]
        if kind == "tool_call":
            if last_decision != body or body not in admissible(p, rows):
                raise ValueError(f"Action {n} violated the tandem gate")
            calls[n] = body
            last_decision = None
        if kind == "tool_result":
            action = {k:body[k] for k in ("tool","args")}
            if action != calls.pop(body["call"], None) or action not in admissible(p, rows):
                raise ValueError("Unscheduled tool output")
            folder = j.root/body["folder"]
            tool, args = action["tool"], action["args"]
            if tool in (*ENGINES, "series"):
                curve = np.loadtxt(folder/"curve.csv", delimiter=",", skiprows=1)
                if tool == "scaps":
                    from .scaps import terminal_curve
                    np.testing.assert_allclose(curve, np.column_stack(terminal_curve(folder)), atol=1e-12, rtol=0)
                if tool == "series":
                    np.testing.assert_allclose(curve, assemble(p, rows, args, j.root), atol=1e-10, rtol=0)
                    if series_output(p, curve, args["thickness_nm"]) != body["output"]:
                        raise ValueError("Combined curve differs on replay")
                if operating_points(*curve.T, p["incident_W_m2"]) != body["output"]["metrics"]:
                    raise ValueError("Operating points differ on replay")
            if tool == "lock_target" and body["output"]["metrics"]["target_pce_pct"] != round(
                    p["published"]["pce_pct"]+p["post_reproduction_improvement_pp"],4):
                raise ValueError("Screening target differs from the post-reproduction rule")
            rows.append(body)
        if kind == "critic":
            r = rows[-1]
            nm = r["args"]["thickness_nm"]
            lock = retrieve(rows, "lock_target")
            target = lock["output"]["metrics"]["target_pce_pct"] if lock and nm != p["top_absorber_nm"] else None
            if body["call"] != r["call"] or body["verdict"] != assessment(p, rows, nm, target):
                raise ValueError("Numerical verdict differs on replay")
        if kind == "run_status":
            state = status(p, rows)
            if body != report(p,rows,state if state != "RUNNING" else "BLOCKED"):
                raise ValueError("Campaign status differs on replay")
            last_status = body
    if final:
        if not last_status or json.loads((j.root/"result.json").read_bytes()) != last_status:
            raise ValueError("Final report missing or altered")
    return rows, {"verified":True, "status":last_status["status"] if final else status(p,rows),
                  "head":head, "tool_results":len(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run","verify"])
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--scaps", default=os.getenv("SCAPS_EXE",""))
    parser.add_argument("--endpoint", default="http://127.0.0.1:18236/v1")
    parser.add_argument("--model", default="pv-planner")
    a = parser.parse_args()
    p = protocol()
    if a.command == "verify" and not (a.run_dir/"journal.sqlite3").is_file():
        parser.error("Missing tandem journal")
    a.run_dir.mkdir(parents=True,exist_ok=True)
    with FileLock(a.run_dir/".run.lock", timeout=0), tempfile.TemporaryDirectory(prefix="pv2tconfig_") as tmp:
        os.environ["SOLCORE_USER_DATA"] = tmp
        os.environ["MPLCONFIGDIR"] = tmp
        j = Journal(a.run_dir)
        try:
            if a.command == "verify":
                _, result = replay(j, p, final=True)
                print(json.dumps(result,indent=2))
                return 0
            if urlsplit(a.endpoint).hostname not in ("127.0.0.1","localhost","::1"):
                parser.error("Tandem planner must use a local loopback endpoint")
            current = manifest()
            old = next(j.events(), None)
            if old and (old[2] != "manifest" or old[3] != current):
                raise ValueError("Use a fresh directory for a different implementation or runtime")
            if not old:
                j.log("manifest",current)
            rows, _ = replay(j,p)
            machine = {"model":a.model, "endpoint":a.endpoint, "weights_and_server_sha256":
                       {name:digest(os.environ[name]) for name in ("PV_MODEL_FILE","PV_SERVER_FILE") if os.getenv(name)},
                       "scaps_sha256":digest(Path(a.scaps)), "reference_doi":p["reference_doi"]}
            old_machine = next((b for _,_,k,b,*_ in j.events() if k=="campaign"),None)
            if old_machine and any(old_machine[k]!=machine[k] for k in machine if k!="endpoint"):
                raise ValueError("Resume requires the original simulator and planner")
            j.log("campaign",machine)
            result = run(j,p,rows,a.endpoint,a.model,a.scaps)
            print(json.dumps({k:result[k] for k in ("label","status","target_pce_pct")},indent=2))
            return 0 if result["status"] == "TARGET_MET" else 2
        finally:
            j.db.close()


if __name__ == "__main__":
    raise SystemExit(main())


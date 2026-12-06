"""A tandem tool menu for the existing boxed planner and LangGraph."""
import contextlib
import json
from pathlib import Path

import numpy as np
from langgraph.graph import START, END, StateGraph

from ..agent import call, decide, key, State
from ..physics import operating_points, write_curve
from ..retrieval import materials, literature, web_search
from .electrical import critic, curve_rmse, reference_subcells, series, solcore_subcell
from .reference import REF, LABEL, numeric_pairs
from .scaps import native

ENGINES = ("solcore", "scaps")
CELLS = ("top", "bottom")


def retrieve(rows, tool, **args):
    return next((r for r in rows if r["tool"] == tool and r["args"] == args), None)


def truth(p):
    return {**reference_subcells(), "tandem": p["published"]}


def assessment(p, rows, nm, target=None):
    engines = {}
    for e in ENGINES:
        engine = {}
        for c in CELLS:
            r = retrieve(rows, e, thickness_nm=nm, cell=c)
            if r:
                engine[c] = r["output"]["metrics"]
        combined = retrieve(rows, "series", thickness_nm=nm, engine=e)
        if combined:
            engine.update(tandem=combined["output"]["metrics"], curve_rmse_V=combined["output"].get("curve_rmse_V"))
        engines[e] = engine
    ref = truth(p) if nm == p["top_absorber_nm"] else None
    return critic(p, engines, ref, target)


def admissible(p, rows):
    nm = p["top_absorber_nm"]
    research = [call("reference"), call("method"),
                call("literature", provider="semantic_scholar", query="DOI:10.3390/pr14091415"),
                call("literature", provider="arxiv", query="perovskite silicon tandem transfer matrix SCAPS"),
                call("web", query="CsSnBr3 Si Paz Totolhua Mendeley tandem 250 130")]
    research += [call("materials", formula=f) for f in p["material_lookup"]]
    options = list(research)
    ready = all(retrieve(rows, name) for name in ("reference","method")) and all(
        retrieve(rows, "materials", formula=f) for f in p["material_lookup"])
    lock = retrieve(rows, "lock_target")
    if ready:
        options.extend(device_menu(rows, nm))
        if all(retrieve(rows, "series", thickness_nm=nm, engine=e) for e in ENGINES):
            if assessment(p, rows, nm)["passed"] and p["reference_inputs_fully_verified"]:
                options.append(call("lock_target"))
                if lock:
                    for candidate in p["thickness_grid_nm"]:
                        options.extend(device_menu(rows, candidate))
    done = {key(r) for r in rows}
    return [op for op in options if key(op) not in done]


def device_menu(rows, nm):
    actions = [call("optics", thickness_nm=nm)]
    if retrieve(rows, "optics", thickness_nm=nm):
        for e in ENGINES:
            actions.extend(call(e, thickness_nm=nm, cell=c) for c in CELLS)
            if all(retrieve(rows, e, thickness_nm=nm, cell=c) for c in CELLS):
                actions.append(call("series", thickness_nm=nm, engine=e))
    return actions


def status(p, rows):
    nm = p["top_absorber_nm"]
    if all(retrieve(rows, "series", thickness_nm=nm, engine=e) for e in ENGINES):
        if not assessment(p, rows, nm)["passed"]:
            return "REPRODUCTION_FAILED"
        if not p["reference_inputs_fully_verified"]:
            return "REFERENCE_INPUTS_INCOMPLETE"
    lock = retrieve(rows, "lock_target")
    if lock:
        target = lock["output"]["metrics"]["target_pce_pct"]
        if any(assessment(p, rows, n, target)["passed"] for n in p["thickness_grid_nm"]):
            return "TARGET_MET"
        if all(retrieve(rows,"series",thickness_nm=n,engine=e) for n in p["thickness_grid_nm"] for e in ENGINES):
            return "SEARCH_EXHAUSTED"
    return "RUNNING"


def assemble(p, rows, args, root):
    nm, e = args["thickness_nm"], args["engine"]
    curves = [np.loadtxt(root/retrieve(rows, e, thickness_nm=nm, cell=c)["folder"]/"curve.csv",
                         delimiter=",", skiprows=1) for c in CELLS]
    return series(*curves)


def series_output(p, curve, nm):
    rmse = None
    if nm == p["top_absorber_nm"]:
        reference = numeric_pairs(REF/"JV_tandem_interpolated.txt")[::-1]
        currents = np.array(p["curve_test_current_fractions"])*p["published"]["jsc_mA_cm2"]
        rmse = curve_rmse(curve, reference, currents)
    return {"metrics": operating_points(*curve.T, p["incident_W_m2"]), "curve_rmse_V": rmse}


def execute(j, p, rows, action, scaps):
    if action not in admissible(p, rows):
        raise ValueError("Tandem action outside frozen menu")
    tool, args = action["tool"], action["args"]
    n = j.log("tool_call", action)
    folder = j.root/"calls"/f"{n:04}-{tool}"
    folder.mkdir(parents=True)
    try:
        with (folder/"tool.log").open("w", encoding="utf-8") as f, contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
            if tool == "reference":
                output = {"metrics": p["published"], "reference": p["reference_doi"],
                          "input_limitations": p["source_limitations"]}
            elif tool == "method":
                # Scientific source is identified by arXiv ID, independent of search ranking.
                resp = j.http("GET", "https://arxiv.org/abs/2308.01132")
                if "Rafieipour" not in resp.text:
                    raise ValueError("Unrecognized coupling-method record")
                output = {"urls": ["https://arxiv.org/abs/2308.01132"]}
            elif tool in ("materials", "literature", "web"):
                output = {"materials": materials, "literature": literature, "web": web_search}[tool](j.http, **args)
            elif tool == "optics":
                from .optics import simulate
                output = simulate(p, args["thickness_nm"], folder)
            elif tool in ENGINES:
                nm, cell = args["thickness_nm"], args["cell"]
                optical = retrieve(rows, "optics", thickness_nm=nm)
                if tool == "solcore":
                    output = solcore_subcell(cell, optical["output"]["metrics"][cell+"_absorbed_mA_cm2"], p, folder)
                else:
                    path = j.root/optical["folder"]/(cell+".gen")
                    limiting = min(CELLS, key=lambda c: optical["output"]["metrics"][c+"_absorbed_mA_cm2"])
                    output = native(cell, p, nm, path, scaps, folder, limiting)
            elif tool == "series":
                curve = assemble(p, rows, args, j.root)
                write_curve(folder, *curve.T)
                output = series_output(p, curve, args["thickness_nm"])
            elif tool == "lock_target":
                output = {"metrics": {"target_pce_pct": round(p["published"]["pce_pct"]+p["post_reproduction_improvement_pp"], 4)}}
            else:
                raise ValueError(tool)
    except Exception as exc:
        j.log("tool_error", {**action, "call": n, "error": str(exc), "files": j.hashes(folder.iterdir())})
        raise
    row = {**action, "call": n, "output": output, "folder": folder.relative_to(j.root).as_posix(),
           "files": j.hashes(folder.iterdir())}
    j.log("tool_result", row)
    return row


def report(p, rows, state):
    nm = p["top_absorber_nm"]
    lock = retrieve(rows, "lock_target")
    target = lock["output"]["metrics"]["target_pce_pct"] if lock else None
    designs = sorted({r["args"]["thickness_nm"] for r in rows if r["tool"]=="optics"})
    return {"label": LABEL, "status": state, "reference_doi": p["reference_doi"],
            "target_pce_pct": target, "reproduction": assessment(p, rows, nm),
            "screened": {str(n): assessment(p, rows, n, target) for n in designs if n != nm},
            "measurements": [{**r["args"], "tool": r["tool"], **r["output"]["metrics"], "folder": r["folder"]}
                             for r in rows if r["tool"] in (*ENGINES,"series","optics")]}


def run(j, p, rows, endpoint, model, scaps):
    failed = set()
    def choose(_):
        state = status(p, rows)
        if state != "RUNNING":
            return {"status": state}
        menu = [x for x in admissible(p, rows) if key(x) not in failed]
        if not menu:
            return {"status": "BLOCKED"}
        locked = retrieve(rows, "lock_target")
        target = locked["output"]["metrics"]["target_pce_pct"] if locked else None
        try:
            op = decide(j, menu, rows, {**p, "target": {"value": target}}, endpoint, model)
        except Exception as exc:
            j.log("planner_error", {"error": str(exc)})
            return {"status": "BLOCKED"}
        return {"action": op, "status": "RUNNING"}

    def act(state):
        op = state["action"]
        print(op, flush=True)
        try:
            row = execute(j, p, rows, op, scaps)
        except Exception as exc:
            failed.add(key(op))
            print(f"Tool error: {exc}", flush=True)
        else:
            rows.append(row)
            if op["tool"] in (*ENGINES,"series"):
                lock = retrieve(rows,"lock_target")
                target = lock["output"]["metrics"]["target_pce_pct"] if lock else None
                nm = op["args"]["thickness_nm"]
                j.log("critic", {"call":row["call"], "verdict":assessment(p, rows, nm, target if nm!=p["top_absorber_nm"] else None)})
        return {"status":"RUNNING"}

    graph = StateGraph(State)
    graph.add_node("choose", choose)
    graph.add_node("act", act)
    graph.add_edge(START, "choose")
    graph.add_conditional_edges("choose", lambda s: "act" if s["status"] == "RUNNING" else END)
    graph.add_edge("act", "choose")
    state = graph.compile().invoke({"status":"RUNNING"}, {"recursion_limit":1000})
    result = report(p, rows, state["status"])
    j.log("run_status", result)
    path = j.root/"result.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)
    return result


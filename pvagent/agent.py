"""Fixed action menus, constrained selection and shared journaled tool transport."""
import json
from typing import TypedDict

from .critic import result_summary
from .diagnostics import CHECKS, diagnose
from .physics import check_inputs, solcore_run
from .device_simulator.published import device_run
from .retrieval import citations, literature, materials, references, web_search
from .tandem import ideal_tandem
from .studies import catalog_actions


def call(tool, **args):
    return {"tool": tool, "args": args}


def key(action):
    return json.dumps([action["tool"], action["args"]], sort_keys=True)


def reproduction_failure(reproduction):
    if not any(check["status"] == "missed" for check in reproduction.values()):
        return None
    details = []
    for engine, check in reproduction.items():
        if check["status"] == "missing":
            details.append(f"{engine}: no completed baseline run.")
        for metric, miss in check["failed_metrics"].items():
            if miss["absolute_error"] is None:
                details.append(f"{engine} {metric}: non-finite baseline result.")
                continue
            relative = miss["relative_error_pct"]
            percent = f"{relative:.6g}% of reference" if relative is not None else "relative error undefined"
            excess_pct = miss["excess_over_tolerance_pct"]
            excess = f" ({excess_pct:.6g}% above limit)" if excess_pct is not None else ""
            unit = {"voc_V": "V", "jsc_mA_cm2": "mA/cm2", "ff_pct": "pp", "pce_pct": "pp"}[metric]
            details.append(f"{engine} {metric}: absolute error {miss['absolute_error']:.6g} {unit} "
                           f"({percent}), exceeds tolerance {miss['tolerance']:.6g} {unit} "
                           f"by {miss['excess_over_tolerance']:.6g} {unit}{excess}.")
    return " ".join([*details, "Human review is required before screening."])


def candidates(results, protocol, verdict=None):
    """Compile admissible calls. The model chooses their order and which designs to evaluate."""
    done = {key(r) for r in results}
    mode = result_summary(results, protocol) if verdict is None else verdict
    if any(check["status"] == "missed" for check in mode["reproduction"].values()):
        return []
    if "catalog" in protocol:
        return catalog_actions(results, protocol, mode)
    baseline = protocol["reference_rs_ohm_cm2"]
    options = [
        call("literature", provider="semantic_scholar", query="DOI:"+protocol["source_doi"]),
        call("materials", formula=protocol["hill_formula"]),
        call("literature", provider="arxiv", query="perovskite tandem solar cells"),
        call("web", query="Mixed Sn Pb Perovskite Simulation Saygili open device definition exported J-Vs"),
    ]
    evidence = {r["tool"] for r in results}
    if "materials" in evidence:
        options.append(call("solcore", rs=baseline))
        if mode["reproduction"]["solcore"]["passed"]:
            options.append(call("helioloop_device", rs=baseline))
    if mode["reference_validated"]:
        options.append(call("tandem_reference"))
        sol = {r["args"]["rs"]: r["output"]["metrics"] for r in results if r["tool"] == "solcore"}
        secondary = {r["args"]["rs"] for r in results if r["tool"] == "helioloop_device"}
        target = protocol["target"]["value"]
        pending = [rs for rs, m in sol.items() if m["pce_pct"] >= target and rs not in secondary]
        if pending:
            return [call("helioloop_device", rs=rs) for rs in pending]
        # At maximum power, d(Pmax)/dRs = -Jmpp^2. Use it to propose a
        # resistance change from the latest Solcore observation below target.
        last_rs = next(reversed(sol))
        m = sol[last_rs]
        slope = (m["jmpp_mA_cm2"]/1000)**2 * 1000  # efficiency pp/(ohm cm2) at one sun
        step = max(0.10, (target-m["pce_pct"]+0.05)/slope)
        proposals = [last_rs-step, last_rs-0.5*step, 0.5*(last_rs+0.20), 0.20]
        for rs in dict.fromkeys(round(min(baseline, max(0.20, v)), 2) for v in proposals):
            options.append(call("solcore", rs=rs))
        if all(a["tool"] != "solcore" or key(a) in done for a in options):
            # A failed independent check excludes that candidate. Remaining finite
            # grid points are still eligible, even when the gradient proposal repeats.
            remaining = [i/100 for i in range(20,367) if i/100 not in sol]
            if remaining:
                options.append(call("solcore", rs=min(remaining, key=lambda x: abs(x-last_rs))))
    return [a for a in options if key(a) not in done]


def diagnostic_candidates(diagnostics):
    """Each check is a prerequisite for the next. Never offer a design here."""
    done = {d["check"] for d in diagnostics}
    return [call("diagnose", check=name) for name in CHECKS if name not in done][:1]


def record_diagnostic(results, diagnostics, observation):
    if call("diagnose", check=observation["check"]) not in diagnostic_candidates(diagnostics):
        raise ValueError("Unexpected or repeated diagnostic")
    diagnostics.append(observation)
    if observation["restart_baseline"]:
        # The append-only journal retains the old measurements. Neither engine
        # nor any candidate from the previous projection counts in this attempt.
        results[:] = [r for r in results if r["tool"] not in {"solcore", "helioloop_device"}]


def observation(row):
    result = row["output"]
    if "metrics" in result:
        return {"action": {k: row[k] for k in ("tool","args")}, "metrics": result["metrics"]}
    if row["tool"] == "materials":
        return {"formula_matches": result["total"]}
    if "papers" in result:
        return {"paper_count": len(result["papers"])}
    return {"url_count": len(result.get("urls", []))}


def decide(journal, options, results, protocol, planner):
    choices = {f"A{i+1}": a for i, a in enumerate(options)}
    context = {"admissible_calls": choices}
    if options[0]["tool"] == "diagnose":
        instruction = ("Select the next permitted baseline check. Return only its action identifier. "
                       "Do not diagnose, suggest fixes, or provide explanations.")
    else:
        context.update(campaign=protocol["purpose"], benchmark_pct=protocol["target"]["value"],
                       recent_observations=[observation(r) for r in results[-6:]])
        instruction = (
            "You operate one computational perovskite PV research campaign. Choose the next tool call. "
            "Use relevant literature and exact-formula evidence. Reproduce the known device with both "
            "engines, then choose a design that addresses the measured efficiency shortfall. "
            "Cross-check any qualifying Solcore prediction. Only the critic can accept a result. "
            "Return only an admissible action identifier.")
    messages = [{"role": "system", "content": instruction},
        {"role": "user", "content": json.dumps(context, ensure_ascii=True)}]
    selected = planner.pick(journal, choices, messages)
    if not isinstance(selected, str) or selected not in choices:
        raise ValueError("Invalid action identifier")
    action = choices[selected]
    journal.log("decision", {"model": planner.model, "selected": selected, "menu": choices, "action": action})
    return action


def run_tool(journal, action, protocol):
    check_inputs()
    tool, args = action["tool"], action["args"]
    index = journal.log("tool_call", action)
    folder = journal.root / "calls" / f"{index:04}-{tool}"
    folder.mkdir(parents=True)
    try:
        from .research import ResearchLead
        from .simulation import SimulationLead
        worker = SimulationLead if tool in SimulationLead.tools else ResearchLead
        output = worker.execute(journal, folder, action, protocol)
    except Exception as exc:
        journal.log("tool_error", {"call": index, **action, "error": str(exc),
                                  "files": journal.hashes(folder.iterdir())})
        raise
    row = {**action, "call": index, "output": output, "files": journal.hashes(folder.iterdir())}
    journal.log("tool_result", row)
    return row


class State(TypedDict, total=False):
    action: dict
    status: str
    message: str


def run(journal, protocol, planner):
    """Compatibility entry point for the single-junction team."""
    from .team import cooperate
    return cooperate(journal, protocol, planner)


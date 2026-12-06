"""Deterministic campaign report. Built from the ledger and tool records only."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from .. import CLAIM_LABEL
from ..benchmark import candidate_ineligibility
from .campaign import dump_json

if TYPE_CHECKING:
    from .campaign import Campaign

STOP_TEXT = {
    "benchmark": "the benchmark's stopping condition was satisfied",
    "halted_by_agent": "the agent halted the investigation",
    "step_budget_exhausted": "the step budget was exhausted",
    "simulation_budget_exhausted": "the candidate-simulation budget was exhausted",
    "no_valid_action": "the policy failed to produce a valid action three times in a row",
    "paused": "it is paused after an operator step and can be continued",
}


def outcome_sentence(objective_name: str, status: str, stop_reason: str) -> str:
    """What may be said about the result. The wording is fixed per status."""
    if objective_name != "screening":
        if status == "MET":
            return "Benchmark met: every item was reproduced or retrieved within its fixed tolerance."
        return "Benchmark NOT met."
    if status == "CROSS_VALIDATED":
        return ("Target met in simulation and cross-validated: the candidate reaches the threshold in Solcore, and SCAPS-1D "
                "agrees within the locked tolerances. This is a computational screening result, not a measurement.")
    if status == "MET_SOLCORE_ONLY":
        return ("Target met in Solcore only. Cross-validation pending: no SCAPS-1D result has been ingested, so the candidate "
                "is not cross-validated and must not be reported as such.")
    if status == "CROSS_VALIDATION_FAILED":
        return "Target NOT met: every candidate that reached the threshold in Solcore failed SCAPS-1D confirmation."
    return "Target NOT met."


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return ["none"]
    return ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)] + ["| " + " | ".join(r) + " |" for r in rows]


def _num(value, digits=2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def render_report(campaign: "Campaign", state: dict) -> str:
    locks, records, objective = campaign.locks, campaign.ctx.records, campaign.objective
    verdict, stop_reason = state["verdict"], state["stop_reason"]
    start = campaign.ledger.read()[0]["payload"]
    out = [
        f"# Campaign report: {objective.title}",
        "",
        f"**{CLAIM_LABEL}**",
        "",
        "## Outcome",
        "",
        f"- Status: `{verdict['status']}`",
        f"- {outcome_sentence(objective.name, verdict['status'], stop_reason)}",
        f"- Benchmark: {verdict['reason']}",
        f"- The loop stopped because {STOP_TEXT.get(stop_reason, stop_reason)}, after {state['step']} steps.",
    ]
    if start["gate_override"]:
        out.append("- GATE OVERRIDE: this run bypassed the gate requirement. It is a dry run and none of its candidates count toward the target.")
    if state.get("halted"):
        out.append(f"- Agent's stated reason for halting ({state['halted']['category']}, model-written): {state['halted']['rationale']}")

    out += [
        "",
        "## What this does and does not show",
        "",
        "- Every number below was produced by a tool call recorded in the ledger. None was written by the language model.",
        "- Simulation results are predictions of a stated model under stated assumptions. No device was fabricated or measured.",
        "- The verdict is arithmetic on those records against a target fixed in advance "
        f"(`TARGET.lock.json`, sha256 `{locks.target_sha256[:16]}...`).",
        "",
        "## Run",
        "",
        f"- Objective: {objective.name} ({objective.title})",
        f"- Policy: {start['policy']}",
        f"- Engine: {start['engine']}; code commit {start['git_commit']}"
        + (" with uncommitted changes to the code or locked files" if start.get("git_dirty") else ""),
        f"- Gates passed when the run started: {', '.join(start['gates_passed']) or 'none'}",
        f"- Report written: {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
        "",
        "## Benchmark checks",
        "",
    ]
    rows = []
    for check in verdict["checks"]:
        label = check.get("case") or check.get("record")
        passed = check.get("passed", check.get("meets_threshold"))
        detail = check.get("detail") or "; ".join(check.get("ineligible_because") or []) or (
            f"PCE {check['pce_percent']:.2f} %; cross-validation: {check.get('cross_validation') or 'n/a'}" if "pce_percent" in check else "")
        rows.append([str(label), "pass" if passed else "fail", detail])
    out += _table(["item", "result", "detail"], rows)

    out += ["", "## Simulations", ""]
    rows = []
    for sim in records.simulations:
        m = sim.metrics
        spec = ", ".join(f"{k}={v}" for k, v in sim.spec.items() if k not in ("architecture", "fidelity"))
        counts = "-"
        if sim.mode == "candidate":
            reasons = candidate_ineligibility(sim, locks, records, campaign.gates_passed)
            counts = "yes" if not reasons else "no: " + "; ".join(reasons)
        rows.append([sim.record_id, sim.mode, f"{sim.architecture} / {sim.fidelity}", sim.reference_case_id or (sim.candidate or {}).get("absorber") or "-",
                     spec, _num(m.pce_percent), _num(m.voc_V, 3), _num(m.jsc_mA_cm2), _num(m.ff_percent, 1),
                     "yes" if sim.plausible else "NO", counts, "; ".join(sim.warnings) or "-"])
    out += _table(["id", "mode", "type", "case / absorber", "specification", "PCE %", "Voc V", "Jsc mA/cm2", "FF %", "plausible", "counts", "warnings"], rows)

    out += ["", "## Evidence", ""]
    rows = []
    for ev in records.evidence:
        query = ev.query.get("doi") or ev.query.get("query") or ev.query.get("formula") or ev.query.get("elements")
        top = "; ".join(filter(None, [(i.doi or i.item_id or i.url or "") for i in ev.items[:3]]))
        rows.append([ev.evidence_id, ev.kind, str(query), ", ".join(ev.sources_ok) or "-", ", ".join(ev.sources_failed) or "-", str(len(ev.items)), top or "-"])
    out += _table(["id", "kind", "query", "sources answered", "sources unavailable", "items", "first items"], rows)

    out += ["", "## SCAPS-1D cross-validation", ""]
    if not records.cross_validations:
        out.append("No cross-validation was prepared or ingested in this run.")
    for xv in records.cross_validations:
        line = f"- {xv.xval_id} for {xv.simulation_record_id}: **{xv.status}**"
        if xv.status == "prepared":
            line += f". Package: `{xv.package_dir}`. SCAPS-1D has not been run; there is no cross-validation result."
        if xv.scaps_metrics:
            s = xv.scaps_metrics
            line += (f". SCAPS tandem: PCE {s.pce_percent:.2f} %, Voc {s.voc_V:.3f} V, Jsc {s.jsc_mA_cm2:.2f} mA/cm2, FF {s.ff_percent:.1f} %; "
                     f"differences from Solcore {({k: round(v, 3) for k, v in xv.deltas.items()})}; within tolerance {xv.within_tolerance}; "
                     f"SCAPS itself meets the threshold: {xv.meets_threshold}")
        out.append(line)
        out += [f"  - {note}" for note in xv.notes]

    out += ["", "## Decision log", "", "Rationales are written by the policy. They are context for a reviewer, not evidence.", ""]
    rows = []
    results = {e["payload"]["step"]: e["payload"] for e in campaign.ledger.read() if e["kind"] == "tool_result"}
    for entry in campaign.ledger.read():
        if entry["kind"] != "decision":
            continue
        d = entry["payload"]
        result = results.get(d["step"], {})
        ok = (result.get("outcome") or {}).get("ok")
        error = (result.get("outcome") or {}).get("error") or ""
        rows.append([str(d["step"]), d["tool"], "ok" if ok else "failed", (d.get("rationale") or "-").replace("|", "/").replace("\n", " ")[:400],
                     error.replace("|", "/")[:200] or "-"])
    out += _table(["step", "tool", "result", "rationale (policy-written)", "error"], rows)

    out += [
        "",
        "## Reproducing this run",
        "",
        f"- Ledger: `{campaign.ledger.path.name}` (hash-chained; `pvagent audit --run <this directory>` verifies it).",
        "- `pvagent replay --run <this directory>` re-executes every simulation in the ledger and compares the numbers.",
        f"- Locked files: target `{locks.target_sha256}`, published cases `{locks.cases_sha256}`.",
        "",
    ]
    return "\n".join(out)


def write_report(campaign: "Campaign", state: dict) -> dict:
    text = render_report(campaign, state)
    md_path = campaign.run_dir / "report.md"
    md_path.write_text(text, encoding="utf-8")
    json_path = campaign.run_dir / "report.json"
    dump_json(json_path, {
        "claim_label": CLAIM_LABEL,
        "objective": campaign.objective.name,
        "status": state["verdict"]["status"],
        "stop_reason": state["stop_reason"],
        "steps": state["step"],
        "verdict": state["verdict"],
        "simulations": [s.model_dump(mode="json") for s in campaign.ctx.records.simulations],
        "evidence": [e.model_dump(mode="json") for e in campaign.ctx.records.evidence],
        "cross_validations": [x.model_dump(mode="json") for x in campaign.ctx.records.cross_validations],
        "target_sha256": campaign.locks.target_sha256,
        "cases_sha256": campaign.locks.cases_sha256,
    })
    return {"markdown": md_path.name, "json": json_path.name}

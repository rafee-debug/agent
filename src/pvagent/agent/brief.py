"""The state brief: a deterministic summary of the investigation, rebuilt every step."""

from __future__ import annotations

from ..benchmark import Verdict, candidate_ineligibility
from ..locks import Locks
from ..tools.base import Records
from .objectives import Objective


def _fmt(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def build_brief(
    objective: Objective, locks: Locks, records: Records, verdict: Verdict, step: int, gates_passed: set[str],
    last_result: str | None = None,
) -> str:
    lines = [f"## State after step {step} of at most {objective.max_steps}"]
    n_candidates = sum(1 for s in records.simulations if s.mode == "candidate")
    if objective.max_candidate_simulations:
        lines.append(f"Candidate simulations used: {n_candidates} of {objective.max_candidate_simulations}.")

    lines += ["", "## Benchmark verdict (computed, not judged)", f"{verdict.status}: {verdict.reason}"]
    if verdict.next_required:
        lines.append(f"Required next: {verdict.next_required}.")
    open_checks = [c for c in verdict.checks if not c.get("passed", c.get("meets_threshold", False))]
    for check in open_checks[:14]:
        label = check.get("case") or check.get("record")
        detail = check.get("detail") or "; ".join(check.get("ineligible_because") or []) or "below threshold"
        lines.append(f"- open: {label}: {detail}")

    lines += ["", "## Evidence gathered"]
    if not records.evidence:
        lines.append("none")
    for ev in records.evidence:
        query = ev.query.get("doi") or ev.query.get("query") or ev.query.get("formula") or ev.query.get("elements")
        failed = f"; unavailable: {', '.join(ev.sources_failed)}" if ev.sources_failed else ""
        lines.append(f"- {ev.evidence_id} {ev.kind} [{query}] -> {len(ev.items)} items from {', '.join(ev.sources_ok) or 'no source'}{failed}")

    lines += ["", "## Simulations so far"]
    if not records.simulations:
        lines.append("none")
    else:
        lines.append("| id | mode | design | PCE % | Voc V | Jsc mA/cm2 | FF % | limiting subcell | plausible | counts toward target |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
    for sim in records.simulations:
        spec, m = sim.spec, sim.metrics
        if sim.reference_case_id:
            design = sim.reference_case_id
        elif sim.fidelity == "tmm":
            design = f"Eg {spec['top_bandgap_eV']} eV, {spec['top_thickness_nm']:.0f} nm, ARC {spec['arc_thickness_nm']:.0f} nm"
        else:
            design = ", ".join(f"{k}={v}" for k, v in spec.items() if k.endswith("bandgap_eV"))
        limiting = "-"
        if len(sim.junctions) == 2 and sim.architecture == "tandem_2T":
            limiting = min(sim.junctions, key=lambda j: j.photocurrent_mA_cm2).name
        if sim.mode == "candidate":
            reasons = candidate_ineligibility(sim, locks, records, gates_passed)
            counts = "yes" if not reasons else "no: " + "; ".join(reasons)
        else:
            counts = "no (not a candidate)" if objective.name == "screening" else "-"
        lines.append(
            f"| {sim.record_id} | {sim.mode} | {design} | {_fmt(m.pce_percent)} | {_fmt(m.voc_V, 3)} | {_fmt(m.jsc_mA_cm2)} | "
            f"{_fmt(m.ff_percent, 1)} | {limiting} | {'yes' if sim.plausible else 'NO'} | {counts} |"
        )

    if records.cross_validations:
        lines += ["", "## SCAPS-1D cross-validation"]
        for xv in records.cross_validations:
            extra = ""
            if xv.scaps_metrics:
                extra = f": SCAPS PCE {xv.scaps_metrics.pce_percent:.2f} %, within tolerance {xv.within_tolerance}, meets threshold {xv.meets_threshold}"
            lines.append(f"- {xv.xval_id} for {xv.simulation_record_id}: {xv.status}{extra}")

    if last_result:
        lines += ["", "## Result of your last action", last_result]
    lines += ["", "Choose exactly one tool call for the next step."]
    return "\n".join(lines)

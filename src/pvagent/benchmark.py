"""Deterministic benchmark: the only thing that can end a campaign with success.

Every function here is plain arithmetic over typed tool records. No model text
is read, so no amount of confident prose can move a verdict.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from .ledger import content_hash
from .locks import Locks
from .records import CrossValidationRecord, SimulationRecord
from .tools.base import Records


class Verdict(BaseModel):
    objective: str
    status: str
    stop: bool
    target_met: bool
    reason: str
    checks: list[dict[str, Any]] = Field(default_factory=list)
    best_record_id: str | None = None
    gap: float | None = None
    next_required: str | None = None


# --------------------------------------------------------------------------- lookup

def evaluate_lookup(locks: Locks, records: Records, case_ids: list[str]) -> Verdict:
    """Known published items must have been retrieved through the tools."""
    checks = []
    for case_id in case_ids:
        case = locks.lookup_case(case_id)
        expected = case["expected"]
        found, detail = False, "not retrieved yet"
        for evidence in records.evidence:
            for item in evidence.items:
                if case["kind"] == "literature_record" and evidence.kind == "literature":
                    if (item.doi or "").lower() == expected["doi"].lower():
                        found, detail = True, f"{evidence.evidence_id}: DOI {item.doi} returned by {item.source}"
                elif case["kind"] == "materials_database_record" and evidence.kind == "materials_database":
                    if item.source == expected["database"] and item.item_id == expected["entry_id"]:
                        gap = item.data.get("band_gap_eV")
                        tol = case["tolerance"]["band_gap_eV_abs"]
                        if gap is not None and abs(gap - expected["band_gap_eV"]) <= tol:
                            found, detail = True, f"{evidence.evidence_id}: {item.item_id} band gap {gap} eV (published {expected['band_gap_eV']})"
                        else:
                            detail = f"{evidence.evidence_id}: entry found but band gap {gap} differs from published {expected['band_gap_eV']}"
        checks.append({"case": case_id, "passed": found, "detail": detail})
    met = all(c["passed"] for c in checks)
    return Verdict(
        objective="lookup", status="MET" if met else "NOT_MET", stop=met, target_met=met, checks=checks,
        reason="all known published items were retrieved" if met else "known published items still missing",
    )


# --------------------------------------------------------------------- reproduction

def compare_to_published(locks: Locks, case: dict, record: SimulationRecord) -> dict:
    tolerances = locks.tolerances(case)
    metrics = record.metrics.model_dump()
    rows, passed = [], True
    for name, published in case["published"].items():
        value = metrics[name]
        ok = value is not None and abs(value - published) <= tolerances[f"{name}_abs"]
        passed &= ok
        rows.append({"metric": name, "simulated": value, "published": published,
                     "delta": None if value is None else value - published, "tolerance": tolerances[f"{name}_abs"], "passed": ok})
    return {"passed": passed, "metrics": rows}


def evaluate_reproduction(locks: Locks, records: Records, case_ids: list[str]) -> Verdict:
    """Published cases must be reproduced within the locked tolerances."""
    checks = []
    for case_id in case_ids:
        case = locks.case(case_id)
        expected_spec = {"architecture": case["architecture"], "fidelity": "detailed_balance", **case["spec"]}
        runs = [r for r in records.simulations if r.mode == "reference_case" and r.reference_case_id == case_id]
        if not runs:
            checks.append({"case": case_id, "passed": False, "detail": "not simulated yet"})
            continue
        record = runs[-1]
        if record.spec_sha256 != content_hash(expected_spec):
            checks.append({"case": case_id, "passed": False, "record": record.record_id, "detail": "record was not run with the published specification"})
            continue
        if not record.plausible:
            failed = [g.name for g in record.guards if not g.passed]
            checks.append({"case": case_id, "passed": False, "record": record.record_id, "detail": f"plausibility guards failed: {failed}"})
            continue
        comparison = compare_to_published(locks, case, record)
        worst = max(comparison["metrics"], key=lambda m: abs(m["delta"] or 0) / m["tolerance"])
        checks.append({
            "case": case_id, "passed": comparison["passed"], "record": record.record_id, "metrics": comparison["metrics"],
            "detail": f"largest deviation: {worst['metric']} {worst['delta']:+.4f} (tolerance {worst['tolerance']})",
        })
    met = all(c["passed"] for c in checks)
    n_ok = sum(c["passed"] for c in checks)
    return Verdict(
        objective="reproduction", status="MET" if met else "NOT_MET", stop=met, target_met=met, checks=checks,
        reason=f"{n_ok} of {len(checks)} published cases reproduced within tolerance",
    )


# ------------------------------------------------------------------------ screening

def candidate_ineligibility(record: SimulationRecord, locks: Locks, records: Records, gates_passed: set[str]) -> list[str]:
    """Reasons a simulation record cannot count toward the locked target (empty = eligible)."""
    target = locks.target
    rules, space = target["eligibility"], target["design_space"]
    reasons = []
    if record.mode != rules["mode"]:
        return [f"mode is {record.mode}"]
    if record.engine != rules["engine"] or record.fidelity != rules["fidelity"] or record.architecture != rules["architecture"]:
        reasons.append("wrong engine, fidelity or architecture")
    if record.screening_model_id != rules["screening_model_id"]:
        reasons.append("not run under the locked screening model")
    allowed = {"architecture", "fidelity", "temperature_K", "top_bandgap_eV", "top_thickness_nm", "arc_thickness_nm"}
    if set(record.spec) - allowed:
        reasons.append(f"loss parameters were overridden: {sorted(set(record.spec) - allowed)}")
    if record.spec.get("temperature_K") != target["standard_test_conditions"]["cell_temperature_K"]:
        reasons.append("not at the standard cell temperature")
    for name, bounds in space.items():
        value = record.spec.get(name)
        if value is None or not bounds["min"] <= value <= bounds["max"]:
            reasons.append(f"{name} outside the design space")
    if not record.plausible:
        reasons.append("plausibility guards failed: " + ", ".join(g.name for g in record.guards if not g.passed))
    kinds = [e.kind for e in (records.evidence_by_id(i) for i in record.evidence_ids) if e is not None]
    if kinds.count("materials_database") < rules["min_cited_materials_database_lookups"]:
        reasons.append("no materials-database lookup cited")
    if kinds.count("literature") < rules["min_cited_literature_lookups"]:
        reasons.append("no literature lookup cited")
    if not set(rules["required_gates"]) <= gates_passed:
        reasons.append(f"required gates {rules['required_gates']} not passed")
    return reasons


def cross_validation_state(record_id: str, target: dict, xvals: list[CrossValidationRecord]) -> str:
    """'none', 'awaiting', 'confirmed' or 'failed' for one promising candidate."""
    mine = [x for x in xvals if x.simulation_record_id == record_id]
    if not mine:
        return "none"
    results = [x for x in mine if x.status != "prepared"]
    if not results:
        return "awaiting"
    last = results[-1]
    return "confirmed" if last.status == "agrees" and last.meets_threshold else "failed"


def evaluate_screening(locks: Locks, records: Records, gates_passed: set[str]) -> Verdict:
    """Locked target: a candidate at or above the threshold, then SCAPS confirmation."""
    target = locks.target
    criterion = target["primary_criterion"]
    threshold = criterion["threshold"]
    checks, promising = [], []
    best: tuple[float, str] | None = None
    for record in records.simulations:
        if record.mode != "candidate":
            continue
        reasons = candidate_ineligibility(record, locks, records, gates_passed)
        value = getattr(record.metrics, criterion["metric"])
        eligible = not reasons
        meets = eligible and value >= threshold
        state = cross_validation_state(record.record_id, target, records.cross_validations) if meets else None
        checks.append({"record": record.record_id, "pce_percent": value, "eligible": eligible, "ineligible_because": reasons,
                       "meets_threshold": meets, "cross_validation": state})
        if eligible and (best is None or value > best[0]):
            best = (value, record.record_id)
        if meets:
            promising.append((record.record_id, state))

    gap = None if best is None else threshold - best[0]
    common = dict(objective="screening", checks=checks, best_record_id=best[1] if best else None, gap=gap)
    if not promising:
        reason = "no eligible candidate yet" if best is None else f"best eligible candidate is {best[0]:.2f} %, {gap:.2f} % abs below the threshold of {threshold} %"
        return Verdict(status="NOT_MET", stop=False, target_met=False, reason=reason, **common)
    states = {state for _, state in promising}
    if "confirmed" in states:
        winner = next(rid for rid, state in promising if state == "confirmed")
        return Verdict(status="CROSS_VALIDATED", stop=True, target_met=True, best_record_id=winner, gap=gap,
                       objective="screening", checks=checks,
                       reason=f"{winner} meets the threshold in Solcore and SCAPS-1D confirms it within the locked tolerances")
    if "awaiting" in states:
        waiting = next(rid for rid, state in promising if state == "awaiting")
        return Verdict(status="MET_SOLCORE_ONLY", stop=True, target_met=True, reason=(
            f"{waiting} meets the threshold in Solcore; its SCAPS-1D package is prepared and awaits an external run. Not cross-validated."), **common)
    if "none" in states:
        todo = next(rid for rid, state in promising if state == "none")
        return Verdict(status="MET_SOLCORE_ONLY", stop=False, target_met=True, next_required=f"prepare the SCAPS-1D cross-validation package for {todo}",
                       reason=f"{todo} meets the threshold in Solcore; cross-validation has not been prepared", **common)
    return Verdict(status="CROSS_VALIDATION_FAILED", stop=False, target_met=False,
                   reason="every candidate that met the threshold in Solcore failed SCAPS-1D confirmation", **common)

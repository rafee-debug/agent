"""Protocol audit and replay of a recorded campaign. Deterministic; no model involved."""

from __future__ import annotations

from pathlib import Path

from ..ledger import Ledger
from ..locks import load_locks
from ..tools.base import HttpClient, Records, ToolContext
from ..tools.registry import execute
from .campaign import OPEN_STOPS, is_scaps_ingest, load_records
from .objectives import make_objective

LOOKUP_TOOLS = {"search_literature", "query_materials_database", "web_search"}
VALID_STOPS = {"benchmark", "halted_by_agent", "step_budget_exhausted", "simulation_budget_exhausted", "no_valid_action"}


def audit_run(run_dir: Path, require_lookup_first: bool = True) -> dict:
    """Check that a recorded run followed the protocol. Returns {'passed', 'checks'}."""
    run_dir = Path(run_dir)
    ledger = Ledger(run_dir / "ledger.jsonl")
    start, records, entries = load_records(run_dir)
    locks = load_locks()
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    ok, detail = ledger.verify()
    add("ledger_chain_intact", ok, detail)
    if not entries:
        return {"passed": False, "checks": checks}

    add("locked_files_unchanged", start["target_sha256"] == locks.target_sha256 and start["cases_sha256"] == locks.cases_sha256,
        "run was recorded against the current locked target and cases")

    decisions = [e["payload"] for e in entries if e["kind"] == "decision"]
    results = [e["payload"] for e in entries if e["kind"] == "tool_result"]
    paired = len(decisions) == len(results) and all(d["step"] == r["step"] == i for i, (d, r) in enumerate(zip(decisions, results), start=1))
    add("one_action_per_step", paired, f"{len(decisions)} decisions, {len(results)} executed actions")
    extra = [d["step"] for d in decisions if d.get("tool_calls_emitted", 1) > 1]
    add("single_tool_call_per_turn", True, "all turns" if not extra else f"model emitted several calls at steps {extra}; only the first was executed")

    first_sim = next((r["step"] for r in results if r["tool"] == "run_simulation"), None)
    if first_sim is not None and require_lookup_first:
        earlier = [r for r in results if r["step"] < first_sim and r["tool"] in LOOKUP_TOOLS and r["outcome"]["ok"]]
        add("lookup_before_first_simulation", bool(earlier),
            f"first simulation at step {first_sim}, preceded by {len(earlier)} successful lookups")

    order = {r["outcome"]["evidence"]["evidence_id"]: r["step"] for r in results if r["outcome"].get("evidence")}
    bad = []
    for r in results:
        sim = r["outcome"].get("simulation")
        if sim and sim["mode"] == "candidate":
            bad += [i for i in sim["evidence_ids"] if order.get(i, 10**9) >= r["step"]]
    add("candidates_cite_earlier_evidence", not bad, "all cited evidence precedes its simulation" if not bad else f"bad citations: {bad}")

    hashes = [s.spec_sha256 for s in records.simulations if s.mode == "candidate"]
    add("no_repeated_candidate", len(hashes) == len(set(hashes)), f"{len(hashes)} candidate runs, {len(set(hashes))} distinct")

    objective = make_objective(start["objective"]["name"], locks, start["objective"]["case_ids"] or None, start["objective"]["max_steps"])
    recomputed = objective.evaluate(locks, records, set(start["gates_passed"]))
    logged = [e["payload"] for e in entries if e["kind"] == "benchmark"]
    add("verdict_recomputable_from_records", bool(logged) and logged[-1]["verdict"]["status"] == recomputed.status,
        f"logged {logged[-1]['verdict']['status'] if logged else None}, recomputed {recomputed.status}")

    closed, late = None, []
    for entry in entries:
        payload = entry["payload"]
        if entry["kind"] == "benchmark":
            closed = None if payload["stop_reason"] in OPEN_STOPS else payload["verdict"]["status"]
        elif entry["kind"] == "decision" and closed is not None:
            if not (closed == "MET_SOLCORE_ONLY" and is_scaps_ingest(payload["tool"], payload.get("args"))):
                late.append(payload["step"])
    add("no_action_after_stop", not late, "no action follows a stop, other than SCAPS-1D result ingestion" if not late
        else f"actions taken after the loop had stopped, at steps {late}")

    end = next((e["payload"] for e in reversed(entries) if e["kind"] == "campaign_end"), None)
    if end is None:
        add("ended_by_rule", False, "the run has not ended")
    else:
        consistent = end["stop_reason"] in VALID_STOPS and (end["stop_reason"] != "benchmark" or recomputed.stop)
        add("ended_by_rule", consistent, f"stop reason {end['stop_reason']}, final status {end['status']}")
        add("report_status_matches_verdict", end["status"] == recomputed.status, f"report {end['status']}, benchmark {recomputed.status}")
    return {"passed": all(c["passed"] for c in checks), "checks": checks}


def replay_simulations(run_dir: Path, scratch_dir: Path) -> dict:
    """Re-execute every recorded simulation and compare the metrics with the ledger."""
    start, records, entries = load_records(Path(run_dir))
    locks = load_locks()
    ctx = ToolContext(locks=locks, records=Records(), run_dir=Path(scratch_dir), http=HttpClient(None, mode="offline"),
                      gates_passed=set(start.get("gates_passed", [])), allow_candidates_without_gates=start.get("gate_override", False))
    rows = []
    for entry in entries:
        if entry["kind"] != "tool_result":
            continue
        payload = entry["payload"]
        outcome = payload["outcome"]
        if outcome.get("evidence"):
            ctx.records.evidence.append(next(e for e in records.evidence if e.evidence_id == outcome["evidence"]["evidence_id"]))
        if payload["tool"] != "run_simulation" or not outcome.get("simulation"):
            continue
        again = execute("run_simulation", payload["args"], ctx)
        if again.simulation is None:
            rows.append({"record": outcome["simulation"]["record_id"], "identical": False, "detail": again.error})
            continue
        ctx.records.simulations.append(again.simulation)
        old, new = outcome["simulation"]["metrics"], again.simulation.metrics.model_dump()
        worst = max(abs((old[k] or 0.0) - (new[k] or 0.0)) for k in old)
        rows.append({"record": outcome["simulation"]["record_id"], "identical": worst < 1e-9, "max_abs_difference": worst})
    return {"simulations": len(rows), "all_identical": all(r["identical"] for r in rows), "rows": rows}

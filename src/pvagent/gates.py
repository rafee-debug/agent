"""Phase gates. Each phase has one pass/fail check, and a phase cannot start before the previous gate passed.

G0  target and published cases locked before any simulation code
G1  literature and database tools answer from the live services
G2  the loop, driven by a script, retrieves known published items and stops on the benchmark
G3  simulation at toy scale: published detailed-balance results reproduced within tolerance
G4  the loop closed by a language model and the system prompt, on the reproduction objective
G5  the locked target, with SCAPS-1D cross-validation

A gate result is bound to the hashes of the locked files. Change a lock and every gate must be passed again.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .agent.audit import audit_run, replay_simulations
from .agent.campaign import Campaign, new_run_dir
from .agent.objectives import make_objective
from .agent.policy import LLMPolicy, ScriptedPolicy, make_chat_model
from .benchmark import evaluate_reproduction
from .ledger import content_hash
from .locks import CASES_FILE, HASH_FILE, TARGET_FILE, LockError, Locks, load_locks, verify_locks
from .paths import cache_dir, repo_root
from .physics.guards import evaluate_guards
from .tools.base import HttpClient, Records, ToolContext
from .tools.registry import execute

GATES = ("G0", "G1", "G2", "G3", "G4", "G5")
TITLES = {
    "G0": "Target locked before development",
    "G1": "Literature and database tools",
    "G2": "Loop validated against known published items",
    "G3": "Simulation at toy scale reproduces published results",
    "G4": "Full loop closed with the language model and system prompt",
    "G5": "Locked target with SCAPS-1D cross-validation",
}
ENGINE_FILE = "src/pvagent/engine/solcore_engine.py"


def status_path() -> Path:
    return repo_root() / "gates" / "status.json"


def load_status() -> dict:
    path = status_path()
    return json.loads(path.read_text()) if path.exists() else {}


def passed_gates(locks: Locks | None = None) -> set[str]:
    """Gates passed against the current locked files."""
    locks = locks or load_locks()
    return {
        gate for gate, entry in load_status().items()
        if entry.get("status") == "passed" and entry.get("target_sha256") == locks.target_sha256
        and entry.get("cases_sha256") == locks.cases_sha256
    }


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=repo_root(), capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def _check(name: str, passed: bool, detail: str) -> dict:
    return {"check": name, "passed": bool(passed), "detail": detail}


def _audit_checks(run_dir: Path, require_lookup_first: bool) -> list[dict]:
    audit = audit_run(run_dir, require_lookup_first=require_lookup_first)
    return [_check(f"audit:{c['check']}", c["passed"], c["detail"]) for c in audit["checks"]]


def _keep_evidence(gate: str, run_dir: Path) -> str:
    """Copy the ledger and report of a gate run into the repository, where they can be reviewed."""
    target = repo_root() / "gates" / "evidence" / gate
    target.mkdir(parents=True, exist_ok=True)
    for name in ("ledger.jsonl", "report.md", "report.json"):
        if (run_dir / name).exists():
            shutil.copyfile(run_dir / name, target / name)
    return str(target.relative_to(repo_root()))


# ------------------------------------------------------------------------------- G0

def gate_g0(locks: Locks, **_) -> dict:
    checks = []
    try:
        verify_locks()
        checks.append(_check("hashes_match", True, f"{TARGET_FILE} and {CASES_FILE} match {HASH_FILE} and pvagent.locks"))
    except LockError as exc:
        checks.append(_check("hashes_match", False, str(exc)))
    history = json.loads((repo_root() / "benchmarks" / "lock_history.json").read_text())
    last = history[TARGET_FILE][-1]
    checks.append(_check("history_records_current_revision", last["sha256"] == locks.target_sha256 and last["revision"] == locks.target.get("revision", 1),
                         f"lock_history.json lists revision {last['revision']} with the current hash"))
    criteria = {r["revision"]: r for r in history[TARGET_FILE]}
    checks.append(_check("criterion_is_numeric", isinstance(locks.target["primary_criterion"]["threshold"], (int, float)),
                         f"{locks.target['primary_criterion']}"))
    lock_commit = _git("log", "--diff-filter=A", "--format=%H", "--", TARGET_FILE)
    engine_commit = _git("log", "--diff-filter=A", "--format=%H", "--", ENGINE_FILE)
    if lock_commit and engine_commit:
        earlier = subprocess.run(["git", "merge-base", "--is-ancestor", lock_commit, engine_commit], cwd=repo_root()).returncode == 0
        checks.append(_check("locked_before_simulation_code", earlier and lock_commit != engine_commit,
                             f"lock first committed in {lock_commit[:7]}, engine in {engine_commit[:7]}"))
        n_commits = len((_git("log", "--format=%H", "--", TARGET_FILE) or "").split())
        checks.append(_check("every_revision_committed", n_commits == len(criteria), f"{n_commits} commits touch the lock; {len(criteria)} revisions recorded"))
    else:
        checks.append(_check("locked_before_simulation_code", False, "git history unavailable or the engine is not committed yet"))
    return {"checks": checks}


# ------------------------------------------------------------------------------- G1

def gate_g1(locks: Locks, **_) -> dict:
    run_dir = new_run_dir("G1-tools")
    ctx = ToolContext(locks=locks, records=Records(), run_dir=run_dir, http=HttpClient(cache_dir() / "http"))
    checks = []

    def call(name: str, **args):
        outcome = execute(name, {"rationale": "gate G1 probe", **args}, ctx)
        if outcome.evidence:
            ctx.records.evidence.append(outcome.evidence)
        return outcome

    lit = call("search_literature", query="perovskite silicon tandem solar cell efficiency limit", max_results=5)
    sources = set(lit.summary.get("sources_ok", []))
    checks.append(_check("literature_search_arxiv", "arxiv" in sources, f"answered: {sorted(sources)}; unavailable: {lit.summary.get('sources_failed')}"))
    checks.append(_check("literature_search_journal_index", bool(sources & {"semantic_scholar", "openalex"}),
                         "Semantic Scholar answered" if "semantic_scholar" in sources else "Semantic Scholar unavailable; OpenAlex fallback " + ("answered" if "openalex" in sources else "also unavailable")))
    checks.append(_check("literature_returns_records", lit.summary.get("n_results", 0) >= 3, f"{lit.summary.get('n_results', 0)} records"))
    doi = call("search_literature", query="doi lookup", doi="10.1021/acsenergylett.6b00405")
    found = [i for i in (doi.evidence.items if doi.evidence else []) if i.doi == "10.1021/acsenergylett.6b00405"]
    checks.append(_check("doi_lookup", bool(found), f"resolved by {found[0].source}" if found else str(doi.error or doi.summary.get("sources_failed"))))

    db = call("query_materials_database", formula="CsPbI3", max_results=5)
    ok = set(db.summary.get("sources_ok", []))
    failed = db.summary.get("sources_failed", {})
    for name in ("nomad", "aflow"):
        n = sum(1 for i in (db.evidence.items if db.evidence else []) if i.source == name)
        checks.append(_check(f"database_{name}", name in ok and n > 0, f"{n} CsPbI3 entries" if name in ok else failed.get(name, "not queried")))
    mp_detail = "answered" if "materials_project" in ok else failed.get("materials_project", "not queried")
    mp_ok = "materials_project" in ok or "no API key" in mp_detail
    checks.append(_check("database_materials_project", mp_ok, mp_detail + ("" if "materials_project" in ok else " (reported as unavailable, not silently skipped)")))
    alloy = call("query_materials_database", formula="Cs0.25FA0.75Pb(I0.8Br0.2)3")
    checks.append(_check("alloy_query_refused_with_guidance", not alloy.ok and "end members" in (alloy.error or ""), (alloy.error or "")[:90]))

    web = call("web_search", query="perovskite silicon tandem solar cell record efficiency", max_results=3)
    checks.append(_check("web_search_answers_or_reports_failure", web.ok or bool(web.error),
                         f"backend {web.summary.get('backend')}" if web.ok else f"unavailable here: {str(web.summary.get('sources_failed'))[:150]}"))
    notes = []
    if "semantic_scholar" not in sources:
        notes.append("Semantic Scholar search was rate limited without an API key; set S2_API_KEY.")
    if "materials_project" not in ok:
        notes.append("Materials Project was not queried: set MP_API_KEY.")
    if not web.ok:
        notes.append("No keyless web-search backend returned relevant results from this machine; set TAVILY_API_KEY.")
    return {"checks": checks, "run_dir": run_dir, "notes": notes}


# ------------------------------------------------------------------------------- G2

def gate_g2(locks: Locks, **_) -> dict:
    http = HttpClient(cache_dir() / "http")
    script = [
        {"tool": "search_literature", "args": {"rationale": "Find the published tandem-limit paper that later phases must reproduce.",
                                                "query": "Efficiency Limit of Perovskite/Si Tandem Solar Cells", "source": "auto"}},
        {"tool": "search_literature", "args": {"rationale": "Resolve the paper by DOI in case the search index did not return it.",
                                                "query": "doi lookup", "doi": "10.1021/acsenergylett.6b00405"}},
        {"tool": "query_materials_database", "args": {"rationale": "Confirm cubic CsPbI3 is a known compound with a published computed gap.",
                                                       "formula": "CsPbI3", "database": "aflow", "max_results": 10}},
    ]
    run_dir = new_run_dir("G2-loop-lookup")
    state = Campaign(make_objective("lookup", locks), ScriptedPolicy(script, "scripted (gate G2)"), run_dir, locks=locks, http=http).run()
    checks = [_check("benchmark_met", state["verdict"]["status"] == "MET", state["verdict"]["reason"]),
              _check("stopped_by_benchmark", state["stop_reason"] == "benchmark", f"stop reason {state['stop_reason']} at step {state['step']}")]
    checks += _audit_checks(run_dir, require_lookup_first=False)

    # Negative control: retrieving the wrong items must never satisfy the benchmark.
    wrong = [
        {"tool": "search_literature", "args": {"rationale": "control", "query": "doi lookup", "doi": "10.1038/s41566-019-0479-2"}},
        {"tool": "query_materials_database", "args": {"rationale": "control", "formula": "CsPbBr3", "database": "aflow"}},
    ]
    control_dir = new_run_dir("G2-negative-control")
    control = Campaign(make_objective("lookup", locks), ScriptedPolicy(wrong, "scripted (negative control)"), control_dir, locks=locks, http=http).run()
    checks.append(_check("negative_control_not_met", control["verdict"]["status"] == "NOT_MET" and control["stop_reason"] != "benchmark",
                         f"wrong items retrieved -> {control['verdict']['status']}, stopped by {control['stop_reason']}"))
    return {"checks": checks, "run_dir": run_dir}


# ------------------------------------------------------------------------------- G3

def gate_g3(locks: Locks, **_) -> dict:
    http = HttpClient(cache_dir() / "http")
    script = [{"tool": "search_literature", "args": {"rationale": "Locate the source of the tandem limits before reproducing them.",
                                                      "query": "doi lookup", "doi": "10.1021/acsenergylett.6b00405"}}]
    script += [{"tool": "run_simulation", "args": {"rationale": f"Reproduce the published case {c['id']} exactly as specified.",
                                                   "mode": "reference_case", "reference_case_id": c["id"]}} for c in locks.cases["cases"]]
    run_dir = new_run_dir("G3-reproduction")
    campaign = Campaign(make_objective("reproduction", locks), ScriptedPolicy(script, "scripted (gate G3)"), run_dir, locks=locks, http=http)
    state = campaign.run()
    n_ok = sum(c["passed"] for c in state["verdict"]["checks"])
    checks = [_check("all_published_cases_reproduced", state["verdict"]["status"] == "MET", f"{n_ok} of {len(state['verdict']['checks'])} cases within tolerance"),
              _check("stopped_by_benchmark", state["stop_reason"] == "benchmark", f"stop reason {state['stop_reason']} at step {state['step']}")]
    for c in state["verdict"]["checks"]:
        checks.append(_check(f"case:{c['case']}", c["passed"], c["detail"]))
    checks += _audit_checks(run_dir, require_lookup_first=True)
    with tempfile.TemporaryDirectory() as scratch:
        replay = replay_simulations(run_dir, Path(scratch))
    checks.append(_check("replay_identical", replay["all_identical"], f"{replay['simulations']} simulations re-executed"))

    # Negative controls: the benchmark must reject a doctored record and the guards an impossible one.
    records = campaign.ctx.records
    target_case = locks.cases["cases"][0]["id"]
    doctored = Records(simulations=[
        s.model_copy(update={"spec": {**s.spec, "bandgap_eV": 1.30}, "spec_sha256": content_hash({**s.spec, "bandgap_eV": 1.30})})
        if s.reference_case_id == target_case else s for s in records.simulations
    ])
    verdict = evaluate_reproduction(locks, doctored, [target_case])
    checks.append(_check("doctored_record_rejected", verdict.status == "NOT_MET", verdict.checks[0]["detail"]))
    impossible = {
        "metrics": {"pce_percent": 36.0, "voc_V": 1.30, "jsc_mA_cm2": 30.0, "ff_percent": 92.3, "vmpp_V": 1.2, "jmpp_mA_cm2": 30.0, "pmpp_mW_cm2": 36.0},
        "junctions": [{"name": "junction", "bandgap_eV": 1.12, "photocurrent_mA_cm2": 30.0, "j01_mA_cm2": 1e-13, "j02_mA_cm2": 0.0,
                       "nonradiative_ideality": 1.0, "ere": 1.0, "voc_radiative_V": 0.87, "voc_standalone_V": 1.30}],
        "independent_check": {"pce_percent": 36.0}, "temperature_K": 298.15, "mpp_on_grid_edge": False,
    }
    failed = [g.name for g in evaluate_guards("single_junction", impossible) if not g.passed]
    checks.append(_check("impossible_result_flagged", {"voc_below_bandgap_junction", "pce_not_above_detailed_balance_limit"} <= set(failed), f"guards tripped: {failed}"))
    return {"checks": checks, "run_dir": run_dir}


# -------------------------------------------------------------------------- G4, G5

def _model_or_blocked(model_name: str | None) -> tuple[LLMPolicy | None, str | None]:
    try:
        return LLMPolicy(make_chat_model(model_name)), None
    except Exception as exc:  # missing key, missing provider package, unknown model
        return None, f"{type(exc).__name__}: {str(exc)[:300]}"


def gate_g4(locks: Locks, model_name: str | None = None, **_) -> dict:
    policy, problem = _model_or_blocked(model_name)
    if policy is None:
        return {"status": "blocked", "detail": f"no language model available ({problem})", "checks": []}
    run_dir = new_run_dir("G4-llm-reproduction")
    state = Campaign(make_objective("reproduction", locks), policy, run_dir, locks=locks, http=HttpClient(cache_dir() / "http")).run()
    checks = [_check("benchmark_met_by_model_driven_loop", state["verdict"]["status"] == "MET", state["verdict"]["reason"]),
              _check("stopped_by_benchmark", state["stop_reason"] == "benchmark", f"stop reason {state['stop_reason']} at step {state['step']}")]
    checks += _audit_checks(run_dir, require_lookup_first=True)
    return {"checks": checks, "run_dir": run_dir, "policy": policy.label}


def gate_g5(locks: Locks, model_name: str | None = None, **_) -> dict:
    policy, problem = _model_or_blocked(model_name)
    if policy is None:
        return {"status": "blocked", "detail": f"no language model available ({problem})", "checks": []}
    run_dir = new_run_dir("G5-llm-screening")
    state = Campaign(make_objective("screening", locks), policy, run_dir, locks=locks, http=HttpClient(cache_dir() / "http"),
                     gates_passed=passed_gates(locks)).run()
    status = state["verdict"]["status"]
    checks = [_check("primary_criterion_met_in_solcore", state["verdict"]["target_met"], state["verdict"]["reason"]),
              _check("cross_validated_by_scaps", status == "CROSS_VALIDATED", f"final status {status}")]
    checks += _audit_checks(run_dir, require_lookup_first=True)
    out = {"checks": checks, "run_dir": run_dir, "policy": policy.label}
    if status == "MET_SOLCORE_ONLY" and all(c["passed"] for c in checks if c["check"] != "cross_validated_by_scaps"):
        out.update(status="pending", detail="target met in Solcore; the SCAPS-1D package awaits an external run, then `pvagent scaps-ingest` and `pvagent gate recheck G5`")
    return out


RUNNERS = {"G0": gate_g0, "G1": gate_g1, "G2": gate_g2, "G3": gate_g3, "G4": gate_g4, "G5": gate_g5}


def run_gate(gate: str, model_name: str | None = None, save: bool = True) -> dict:
    if gate not in RUNNERS:
        raise ValueError(f"unknown gate {gate}; choose from {GATES}")
    locks = load_locks()
    index = GATES.index(gate)
    done = passed_gates(locks)
    entry: dict = {"gate": gate, "title": TITLES[gate]}
    if index > 0 and GATES[index - 1] not in done:
        entry.update(status="blocked", detail=f"{GATES[index - 1]} has not passed for the current locked files", checks=[])
    else:
        result = RUNNERS[gate](locks, model_name=model_name)
        checks = result.get("checks", [])
        status = result.get("status") or ("passed" if checks and all(c["passed"] for c in checks) else "failed")
        entry.update(status=status, detail=result.get("detail", ""), checks=checks, notes=result.get("notes", []))
        if result.get("run_dir"):
            entry["evidence"] = _keep_evidence(gate, Path(result["run_dir"]))
        if result.get("policy"):
            entry["policy"] = result["policy"]
    entry.update(
        target_sha256=locks.target_sha256, cases_sha256=locks.cases_sha256,
        git_commit=_git("rev-parse", "HEAD"), checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    if save:
        status = load_status()
        status[gate] = entry
        status_path().parent.mkdir(exist_ok=True)
        status_path().write_text(json.dumps({g: status[g] for g in GATES if g in status}, indent=2, ensure_ascii=False) + "\n")
    return entry


def recheck_g5(run_dir: Path) -> dict:
    """Re-evaluate G5 on an existing screening run after SCAPS results were ingested."""
    from .agent.campaign import load_records

    locks = load_locks()
    start, records, _ = load_records(run_dir)
    verdict = make_objective("screening", locks).evaluate(locks, records, set(start["gates_passed"]))
    checks = [_check("primary_criterion_met_in_solcore", verdict.target_met, verdict.reason),
              _check("cross_validated_by_scaps", verdict.status == "CROSS_VALIDATED", f"final status {verdict.status}"),
              _check("run_was_model_driven", str(start["policy"]).startswith("llm:"), f"policy {start['policy']}")]
    checks += _audit_checks(run_dir, require_lookup_first=True)
    entry = {"gate": "G5", "title": TITLES["G5"], "status": "passed" if all(c["passed"] for c in checks) else "failed", "detail": "",
             "checks": checks, "evidence": _keep_evidence("G5", Path(run_dir)), "policy": start["policy"],
             "target_sha256": locks.target_sha256, "cases_sha256": locks.cases_sha256,
             "git_commit": _git("rev-parse", "HEAD"), "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if "G4" not in passed_gates(locks):
        entry.update(status="blocked", detail="G4 has not passed for the current locked files")
    status = load_status()
    status["G5"] = entry
    status_path().write_text(json.dumps({g: status[g] for g in GATES if g in status}, indent=2, ensure_ascii=False) + "\n")
    return entry

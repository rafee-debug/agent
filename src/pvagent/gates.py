"""Phase gates. Each phase has one pass/fail check, and a phase cannot start before the previous gate passed.

G0  target and published cases locked before any simulation code
G1  literature and database tools answer from the live services
G2  the loop, driven by a script, retrieves known published items and stops on the benchmark
G3  simulation at toy scale: published detailed-balance results reproduced within tolerance
G4  the loop closed by a language model and the system prompt, on the reproduction objective
G5  the locked target, with SCAPS-1D cross-validation

G4 and G5 need a language model. `gate run` drives one through a provider API; `gate recheck --run` evaluates
a run that a tool-calling agent session drove with `pvagent session` and `pvagent step`. Both are judged by the
same checks, read from the run's ledger.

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
from .agent.campaign import Campaign, code_state, load_records, new_run_dir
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


def _keep_evidence(gate: str, run_dir: Path, per_run: bool = False) -> str:
    """Copy the ledger, report and any SCAPS-1D package of a gate run into the repository, where they can be reviewed."""
    target = repo_root() / "gates" / "evidence" / gate
    if per_run:
        target = target / run_dir.name
    target.mkdir(parents=True, exist_ok=True)
    for name in ("ledger.jsonl", "report.md", "report.json"):
        if (run_dir / name).exists():
            shutil.copyfile(run_dir / name, target / name)
    if (run_dir / "scaps").is_dir():
        shutil.copytree(run_dir / "scaps", target / "scaps", dirs_exist_ok=True)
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
    checks.append(_check("web_search_returns_results", web.ok and bool(web.evidence and web.evidence.items),
                         f"backend {web.summary.get('backend')}, {len(web.evidence.items)} results" if web.ok else f"unavailable: {str(web.summary.get('sources_failed'))[:150]}"))
    notes = []
    if "semantic_scholar" not in sources:
        notes.append("Semantic Scholar search was rate limited without an API key; set S2_API_KEY.")
    if "materials_project" not in ok:
        notes.append("Materials Project was not queried: set MP_API_KEY.")
    if web.ok and web.summary.get("backend") == "wikipedia":
        notes.append("General web-search backends returned nothing relevant from this machine; only the Wikipedia fallback answered. Set TAVILY_API_KEY for real web search.")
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

# How a language model can reach the loop. The label of a session is given by whoever opens it;
# nothing in a ledger can prove which model chose the actions, so the gate records the route.
MODEL_ROUTES = {
    "llm:": "provider tool-calling API through LangChain",
    "agent:": "tool-calling agent session stepping the loop with `pvagent session` and `pvagent step`; model name as given when the session was opened",
}
AWAITING_SCAPS = "target met in Solcore; the SCAPS-1D package awaits an external run, then `pvagent scaps-ingest` and `pvagent gate recheck G5`"


def model_route(policy: str) -> str | None:
    return next((text for prefix, text in MODEL_ROUTES.items() if str(policy).startswith(prefix)), None)


def _model_or_blocked(model_name: str | None) -> tuple[LLMPolicy | None, str | None]:
    try:
        return LLMPolicy(make_chat_model(model_name)), None
    except Exception as exc:  # missing key, missing provider package, unknown model
        return None, f"{type(exc).__name__}: {str(exc)[:300]}"


def _recorded_run_checks(locks: Locks, run_dir: Path, objective_name: str) -> tuple[dict, Records, dict | None, list[dict]]:
    """Checks every model-driven gate run must pass, read from its ledger."""
    start, records, entries = load_records(run_dir)
    end = next((e["payload"] for e in reversed(entries) if e["kind"] == "campaign_end"), None)
    locked = make_objective(objective_name, locks)
    asked = start.get("objective", {})
    same = asked.get("name") == objective_name and sorted(asked.get("case_ids") or []) == sorted(locked.case_ids)
    policy = str(start.get("policy"))
    checks = [
        _check("locked_objective_and_budget", same and asked.get("max_steps", 10**9) <= locked.max_steps,
               f"objective {asked.get('name')}, {len(asked.get('case_ids') or [])} cases, at most {asked.get('max_steps')} steps "
               f"(locked: {objective_name}, {len(locked.case_ids)} cases, {locked.max_steps} steps)"),
        _check("run_was_model_driven", model_route(policy) is not None, f"policy {policy}"),
    ]
    return start, records, end, checks


def evaluate_g4(locks: Locks, run_dir: Path) -> dict:
    """G4 on a recorded run: a language model drove the reproduction objective to the benchmark within the protocol."""
    start, records, end, checks = _recorded_run_checks(locks, run_dir, "reproduction")
    verdict = make_objective("reproduction", locks).evaluate(locks, records, set(start.get("gates_passed", [])))
    checks += [
        _check("benchmark_met_by_model_driven_loop", verdict.status == "MET", verdict.reason),
        _check("stopped_by_benchmark", bool(end) and end["stop_reason"] == "benchmark",
               f"stop reason {end['stop_reason']} after {end['steps']} steps" if end else "the run has not ended"),
    ]
    checks += _audit_checks(run_dir, require_lookup_first=True)
    return {"checks": checks, "run_dir": run_dir, "policy": str(start.get("policy"))}


def evaluate_g5(locks: Locks, run_dir: Path) -> dict:
    """G5 on a recorded run: the locked target met in Solcore by a model-driven loop and confirmed by SCAPS-1D."""
    start, records, _, checks = _recorded_run_checks(locks, run_dir, "screening")
    verdict = make_objective("screening", locks).evaluate(locks, records, set(start.get("gates_passed", [])))
    checks += [
        _check("run_started_after_g4", "G4" in start.get("gates_passed", []), f"gates passed when the run started: {start.get('gates_passed')}"),
        _check("primary_criterion_met_in_solcore", verdict.target_met, verdict.reason),
        _check("cross_validated_by_scaps", verdict.status == "CROSS_VALIDATED", f"final status {verdict.status}"),
    ]
    checks += _audit_checks(run_dir, require_lookup_first=True)
    out = {"checks": checks, "run_dir": run_dir, "policy": str(start.get("policy"))}
    if verdict.status == "MET_SOLCORE_ONLY" and all(c["passed"] for c in checks if c["check"] != "cross_validated_by_scaps"):
        out.update(status="pending", detail=AWAITING_SCAPS)
    return out


EVALUATORS = {"G4": evaluate_g4, "G5": evaluate_g5}


def _model_gate(gate: str, objective_name: str, locks: Locks, model_name: str | None) -> dict:
    policy, problem = _model_or_blocked(model_name)
    if policy is None:
        return {"status": "blocked", "detail": f"no language model available ({problem})", "checks": []}
    run_dir = new_run_dir(f"{gate}-llm-{objective_name}")
    Campaign(make_objective(objective_name, locks), policy, run_dir, locks=locks, http=HttpClient(cache_dir() / "http"),
             gates_passed=passed_gates(locks)).run()
    return EVALUATORS[gate](locks, run_dir)


def gate_g4(locks: Locks, model_name: str | None = None, **_) -> dict:
    return _model_gate("G4", "reproduction", locks, model_name)


def gate_g5(locks: Locks, model_name: str | None = None, **_) -> dict:
    return _model_gate("G5", "screening", locks, model_name)


RUNNERS = {"G0": gate_g0, "G1": gate_g1, "G2": gate_g2, "G3": gate_g3, "G4": gate_g4, "G5": gate_g5}


def _entry(gate: str, locks: Locks, result: dict) -> dict:
    checks = result.get("checks", [])
    status = result.get("status") or ("passed" if checks and all(c["passed"] for c in checks) else "failed")
    entry = {"gate": gate, "title": TITLES[gate], "status": status, "detail": result.get("detail", ""), "checks": checks,
             "notes": result.get("notes", [])}
    run_dir = Path(result["run_dir"]) if result.get("run_dir") else None
    if run_dir:
        entry["evidence"] = _keep_evidence(gate, run_dir, per_run=gate in EVALUATORS)
    if result.get("policy"):
        entry.update(policy=result["policy"], transport=model_route(result["policy"]))
    entry.update(target_sha256=locks.target_sha256, cases_sha256=locks.cases_sha256, **code_state(),
                 checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if gate in EVALUATORS:
        entry["attempts"] = _attempts(gate, locks, entry, run_dir)
    return entry


def _attempts(gate: str, locks: Locks, entry: dict, run_dir: Path | None) -> list[dict]:
    """Every run evaluated for this gate against the current locked files, passed or not. The latest evaluation decides."""
    previous = load_status().get(gate, {})
    current = previous.get("target_sha256") == locks.target_sha256 and previous.get("cases_sha256") == locks.cases_sha256
    attempts = list(previous.get("attempts", [])) if current else []
    if run_dir:
        attempts = [a for a in attempts if a["run"] != run_dir.name]
        attempts.append({"run": run_dir.name, "policy": entry.get("policy"), "status": entry["status"], "checked_at": entry["checked_at"],
                         "failed_checks": [c["check"] for c in entry["checks"] if not c["passed"]], "evidence": entry.get("evidence")})
    return attempts


def _save(gate: str, entry: dict) -> None:
    status = load_status()
    status[gate] = entry
    status_path().parent.mkdir(exist_ok=True)
    status_path().write_text(json.dumps({g: status[g] for g in GATES if g in status}, indent=2, ensure_ascii=False) + "\n")


def _blocked_by_order(gate: str, locks: Locks) -> str | None:
    index = GATES.index(gate)
    if index > 0 and GATES[index - 1] not in passed_gates(locks):
        return f"{GATES[index - 1]} has not passed for the current locked files"
    return None


def run_gate(gate: str, model_name: str | None = None, save: bool = True) -> dict:
    if gate not in RUNNERS:
        raise ValueError(f"unknown gate {gate}; choose from {GATES}")
    locks = load_locks()
    blocked = _blocked_by_order(gate, locks)
    result = {"status": "blocked", "detail": blocked, "checks": []} if blocked else RUNNERS[gate](locks, model_name=model_name)
    entry = _entry(gate, locks, result)
    if save:
        _save(gate, entry)
    return entry


def recheck(gate: str, run_dir: Path, save: bool = True) -> dict:
    """Evaluate G4 or G5 on a recorded model-driven run: an agent session, or a screening run after SCAPS-1D results were ingested."""
    if gate not in EVALUATORS:
        raise ValueError("only G4 and G5 are evaluated on recorded runs")
    locks = load_locks()
    result = EVALUATORS[gate](locks, Path(run_dir))
    blocked = _blocked_by_order(gate, locks)
    if blocked:
        result.update(status="blocked", detail=blocked)
    entry = _entry(gate, locks, result)
    if save:
        _save(gate, entry)
    return entry

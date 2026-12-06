"""The research loop as a LangGraph state machine.

    decide -> act -> benchmark -> (stop?) -> decide ... -> report

decide     the policy looks at the state brief and picks one tool call;
act        the call is executed for real and its outcome logged;
benchmark  a pure function of the tool records decides whether the loop ends.

Nothing the policy writes reaches the benchmark except through tool records.
"""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from .. import CLAIM_LABEL, __version__
from ..benchmark import Verdict
from ..engine.solcore_engine import engine_version
from ..ledger import Ledger
from ..locks import Locks, load_locks
from ..paths import cache_dir, repo_root, runs_dir
from ..tools.base import HttpClient, Records, ToolContext, ToolOutcome
from ..tools.registry import execute
from .brief import build_brief
from .objectives import Objective, make_objective
from .policy import Policy

MAX_INVALID_STREAK = 3
OPEN_STOPS = (None, "paused")


def is_scaps_ingest(tool: str | None, args: dict | None) -> bool:
    return tool == "scaps_cross_validation" and (args or {}).get("action") == "ingest"


def closed_reason(entries: list[dict], action: dict | None = None) -> str | None:
    """Why a recorded run accepts no further action, or None while it is open.

    A run that stopped with a SCAPS-1D package awaiting its external run accepts exactly one kind of
    action afterwards: ingesting those results.
    """
    last = next((e["payload"] for e in reversed(entries) if e["kind"] == "benchmark"), None)
    if last is None or last["stop_reason"] in OPEN_STOPS:
        return None
    status = last["verdict"]["status"]
    awaiting = status == "MET_SOLCORE_ONLY"
    if awaiting and action and is_scaps_ingest(action.get("tool"), action.get("args")):
        return None
    tail = "; it accepts only the ingestion of SCAPS-1D results" if awaiting else ""
    return f"this run has ended (stop reason {last['stop_reason']}, status {status}){tail}"


class LoopState(TypedDict, total=False):
    step: int
    history: list[dict]
    decision: dict | None
    verdict: dict
    halted: dict | None
    stop_reason: str | None
    invalid_streak: int
    steps_this_run: int


CODE_PATHS = ("src", "TARGET.lock.json", "benchmarks", "pyproject.toml", "uv.lock")


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=repo_root(), capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def code_state() -> dict:
    """The commit a run was made from, and whether the code or locked files differed from that commit."""
    commit, changes = _git("rev-parse", "HEAD"), _git("status", "--porcelain", "--", *CODE_PATHS)
    return {"git_commit": commit or None, "git_dirty": None if changes is None else bool(changes)}


def new_run_dir(name: str) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = runs_dir() / f"{stamp}-{name}"
    path.mkdir(parents=True, exist_ok=False)
    return path


class Campaign:
    def __init__(
        self,
        objective: Objective,
        policy: Policy,
        run_dir: Path,
        *,
        locks: Locks | None = None,
        http: HttpClient | None = None,
        gates_passed: set[str] | None = None,
        allow_gate_override: bool = False,
    ):
        self.objective = objective
        self.policy = policy
        self.run_dir = Path(run_dir)
        self.locks = locks or load_locks()
        self.gates_passed = set(gates_passed or ())
        self.allow_gate_override = allow_gate_override
        self.ledger = Ledger(self.run_dir / "ledger.jsonl")
        self.ctx = ToolContext(
            locks=self.locks,
            records=Records(),
            run_dir=self.run_dir,
            http=http or HttpClient(cache_dir() / "http"),
            gates_passed=self.gates_passed,
            allow_candidates_without_gates=allow_gate_override,
        )
        self._initial: LoopState = {"step": 0, "history": [], "decision": None, "halted": None, "stop_reason": None, "invalid_streak": 0}
        self._max_new_steps: int | None = None
        self.graph = self._build_graph()

    # ------------------------------------------------------------------ graph

    def _build_graph(self):
        graph = StateGraph(LoopState)
        graph.add_node("decide", self._decide)
        graph.add_node("act", self._act)
        graph.add_node("benchmark", self._benchmark)
        graph.add_node("report", self._report)
        graph.add_edge(START, "decide")
        graph.add_edge("decide", "act")
        graph.add_edge("act", "benchmark")
        graph.add_conditional_edges("benchmark", lambda s: "report" if s.get("stop_reason") else "decide", ["report", "decide"])
        graph.add_edge("report", END)
        return graph.compile()

    def _verdict(self) -> Verdict:
        return self.objective.evaluate(self.locks, self.ctx.records, self.gates_passed)

    def _decide(self, state: LoopState) -> dict:
        step = state["step"] + 1
        last = state["history"][-1]["result_text"] if state["history"] else None
        brief = build_brief(self.objective, self.locks, self.ctx.records, Verdict(**state["verdict"]), state["step"], self.gates_passed, last)
        decision = self.policy.decide(self.objective.describe(self.locks), brief, state["history"], self.ctx.records)
        decision = {"step": step, "call_id": f"call_{step:04d}", **decision}
        self.ledger.append("decision", decision)
        return {"decision": decision}

    def _act(self, state: LoopState) -> dict:
        decision = state["decision"]
        if decision.get("invalid"):
            outcome = ToolOutcome(tool=decision["tool"], ok=False, error=decision["invalid"])
        else:
            outcome = execute(decision["tool"], decision["args"], self.ctx)
        self._absorb(outcome)
        self.ledger.append("tool_result", {
            "step": decision["step"], "call_id": decision["call_id"], "tool": decision["tool"], "args": decision["args"],
            "outcome": outcome.model_dump(mode="json"),
        })
        entry = {"step": decision["step"], "call_id": decision["call_id"], "tool": decision["tool"], "args": decision["args"],
                 "ok": outcome.ok, "result_text": outcome.for_model()}
        return {
            "step": decision["step"],
            "history": state["history"] + [entry],
            "halted": outcome.halt or state.get("halted"),
            "invalid_streak": state.get("invalid_streak", 0) + 1 if decision.get("invalid") else 0,
            "steps_this_run": state.get("steps_this_run", 0) + 1,
        }

    def _absorb(self, outcome: ToolOutcome) -> None:
        records = self.ctx.records
        if outcome.evidence:
            records.evidence.append(outcome.evidence)
        if outcome.simulation:
            records.simulations.append(outcome.simulation)
        if outcome.cross_validation:
            records.cross_validations.append(outcome.cross_validation)

    def _benchmark(self, state: LoopState) -> dict:
        verdict = self._verdict()
        n_candidates = sum(1 for s in self.ctx.records.simulations if s.mode == "candidate")
        limit = self.objective.max_candidate_simulations
        if verdict.stop:
            reason = "benchmark"
        elif state.get("halted"):
            reason = "halted_by_agent"
        elif state.get("invalid_streak", 0) >= MAX_INVALID_STREAK:
            reason = "no_valid_action"
        elif state["step"] >= self.objective.max_steps:
            reason = "step_budget_exhausted"
        elif limit is not None and n_candidates >= limit:
            reason = "simulation_budget_exhausted"
        elif self._max_new_steps is not None and state.get("steps_this_run", 0) >= self._max_new_steps:
            reason = "paused"
        else:
            reason = None
        self.ledger.append("benchmark", {"step": state["step"], "verdict": verdict.model_dump(mode="json"), "stop_reason": reason})
        return {"verdict": verdict.model_dump(mode="json"), "stop_reason": reason}

    def _report(self, state: LoopState) -> dict:
        if state["stop_reason"] == "paused":
            return {}
        from .report import write_report

        paths = write_report(self, state)
        self.ledger.append("campaign_end", {
            "status": state["verdict"]["status"], "stop_reason": state["stop_reason"], "steps": state["step"],
            "report": paths["markdown"], "claim_label": CLAIM_LABEL,
        })
        return {}

    # -------------------------------------------------------------------- run

    def start_payload(self) -> dict:
        return {
            "objective": {"name": self.objective.name, "case_ids": list(self.objective.case_ids), "max_steps": self.objective.max_steps},
            "policy": self.policy.label,
            "target_sha256": self.locks.target_sha256,
            "cases_sha256": self.locks.cases_sha256,
            "engine": engine_version(),
            "pvagent_version": __version__,
            **code_state(),
            "gates_passed": sorted(self.gates_passed),
            "gate_override": self.allow_gate_override,
            "claim_label": CLAIM_LABEL,
        }

    def open(self) -> None:
        """Write the start record of a new run."""
        if not self.ledger.read():
            self.ledger.append("campaign_start", self.start_payload())

    def brief(self) -> str:
        """The state brief the decision maker reads before the next step of a new or resumed run."""
        history = self._initial["history"]
        return build_brief(self.objective, self.locks, self.ctx.records, self._verdict(), self._initial["step"], self.gates_passed,
                           history[-1]["result_text"] if history else None)

    def run(self, max_new_steps: int | None = None) -> LoopState:
        """Run until the benchmark, the agent, or a budget stops the loop."""
        self._max_new_steps = max_new_steps
        self.open()
        state: LoopState = {**self._initial, "verdict": self._verdict().model_dump(mode="json"), "steps_this_run": 0, "stop_reason": None}
        return self.graph.invoke(state, config={"recursion_limit": 4 * self.objective.max_steps + 20})

    # ----------------------------------------------------------------- resume

    @classmethod
    def resume(cls, run_dir: Path, policy: Policy, *, gates_passed: set[str] | None = None, locks: Locks | None = None,
               http: HttpClient | None = None) -> "Campaign":
        """Rebuild a campaign from its ledger so it can take further steps."""
        entries = Ledger(Path(run_dir) / "ledger.jsonl").read()
        if not entries or entries[0]["kind"] != "campaign_start":
            raise ValueError(f"{run_dir} has no campaign ledger")
        start = entries[0]["payload"]
        locks = locks or load_locks()
        if start["target_sha256"] != locks.target_sha256 or start["cases_sha256"] != locks.cases_sha256:
            raise ValueError("this run was recorded against different locked files and cannot be continued")
        objective = make_objective(start["objective"]["name"], locks, start["objective"]["case_ids"] or None, start["objective"]["max_steps"])
        campaign = cls(objective, policy, run_dir, locks=locks, http=http,
                       gates_passed=set(start["gates_passed"]) if gates_passed is None else gates_passed,
                       allow_gate_override=start["gate_override"])
        history, halted = [], None
        for entry in entries:
            if entry["kind"] != "tool_result":
                continue
            payload = entry["payload"]
            outcome = ToolOutcome(**payload["outcome"])
            campaign._absorb(outcome)
            halted = outcome.halt or halted
            history.append({"step": payload["step"], "call_id": payload["call_id"], "tool": payload["tool"], "args": payload["args"],
                            "ok": outcome.ok, "result_text": outcome.for_model()})
        campaign._initial = {"step": len(history), "history": history, "decision": None, "halted": halted,
                             "stop_reason": None, "invalid_streak": 0}
        return campaign


def load_records(run_dir: Path) -> tuple[dict, Records, list[dict]]:
    """Start payload, tool records and raw ledger entries of a finished or paused run."""
    entries = Ledger(Path(run_dir) / "ledger.jsonl").read()
    records = Records()
    for entry in entries:
        if entry["kind"] == "tool_result":
            outcome = ToolOutcome(**entry["payload"]["outcome"])
            if outcome.evidence:
                records.evidence.append(outcome.evidence)
            if outcome.simulation:
                records.simulations.append(outcome.simulation)
            if outcome.cross_validation:
                records.cross_validations.append(outcome.cross_validation)
    return (entries[0]["payload"] if entries else {}), records, entries


def dump_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n")

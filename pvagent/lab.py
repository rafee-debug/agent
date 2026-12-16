"""Journal-driven literature, simulation, critic and debugging roles."""
import json
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import agent
from .critic import result_summary
from .diagnostics import diagnose
from .investigation import diagnose_event
from .planner import IFM_ENDPOINT, InvalidReply


class Evidence:
    """Read the lab's shared event stream without passing outputs through graph state."""

    def __init__(self, protocol):
        self.protocol = protocol
        self.results = []
        self.diagnostics = []
        self.failed = set()
        self.pending = None
        self.verdict = result_summary([], protocol)
        self.cursor = 0
        self.followup = None
        self.failures = {}
        self.retry = None
        self.planner_failure = None

    def apply(self, kind, row):
        if kind in ("tool_error", "critic") and "reviewed_topic" in self.protocol:
            self.followup = diagnose_event(self.protocol, self.results, self.failures, kind, row)
        if kind == "investigation":
            if not self.followup or self.followup != row:
                raise ValueError("Investigation differs from measured evidence")
            if row["next_step"] == "retry_once":
                self.failed.discard(agent.key(self.retry))
            self.followup = None
        if kind == "lab_start":
            self.failed.clear()
            self.planner_failure = None
        elif kind == "planner_error" and row.get("blocking"):
            self.planner_failure = row["cause"]
        elif kind == "tool_result":
            self.results.append(row)
            if row["tool"] in agent.ENGINES:
                self.pending = row
        elif kind == "tool_error":
            self.failed.add(agent.key(row))
            self.retry = row
            self.failures[agent.key(row)] = self.failures.get(agent.key(row), 0) + 1
        elif kind == "critic":
            if row != self.critic_event():
                raise ValueError("Archived critic decision differs from replay")
            self.verdict = {k: v for k, v in row.items() if k not in ("call", "agent")}
            self.pending = None
        elif kind == "diagnostic":
            agent.record_diagnostic(self.results, self.diagnostics, row, self.protocol)
            if row["restart_baseline"]:
                self.verdict = result_summary([], self.protocol)

    def critic_event(self):
        if self.pending is None:
            raise ValueError("No simulation awaiting a critic verdict")
        return {"agent": "critic", "call": self.pending.get("call"),
                **result_summary(self.results, self.protocol)}

    def read(self, journal):
        for n, _, kind, row, *_ in journal.events(after=self.cursor):
            self.apply(kind, row)
            self.cursor = n
        return self

    def route(self):
        """Return a role, a role-local menu and any terminal status."""
        if self.pending is not None:
            return "critic", [], None
        if self.verdict["accepted_designs"]:
            return "finish", [], "TARGET_MET"
        if agent.reproduction_failure(self.verdict["reproduction"]):
            options = agent.diagnostic_candidates(self.diagnostics, self.protocol, self.results)
            return ("debugging", options, None) if options else ("finish", [], "REPRODUCTION_FAILED")
        options = [a for a in agent.candidates(self.results, self.protocol, self.verdict)
                   if agent.key(a) not in self.failed]
        if self.diagnostics and not self.verdict["reference_validated"]:
            # A verified projection change invalidates both baselines. Retry only their prerequisites.
            action = next((a for tool in ("solcore", "helioloop_device", "materials")
                           for a in options if a["tool"] == tool), None)
            options = [action] if action else []
        if not options:
            return "finish", [], "BLOCKED" if self.failed else "SEARCH_EXHAUSTED"
        simulations = [a for a in options if a["tool"] in agent.SIMULATION_TOOLS]
        role, options = ("simulation", simulations) if simulations else ("literature", options)
        return role, options[:6], None

    def report(self, status):
        message = ""
        if status == "REPRODUCTION_FAILED":
            message = agent.reproduction_failure(self.verdict["reproduction"],
                                                 autonomous=bool(self.protocol.get("mission")))
        elif status == "BLOCKED":
            message = self.planner_failure or "See the journal for tool or planner errors before retrying."
        elif status == "SEARCH_EXHAUSTED":
            message = "The admissible search finished without a design meeting the locked target."
        return {"status": status, "message": message, "scope": self.protocol["scope"], **self.verdict,
                "diagnostics": self.diagnostics, "human_review_required": status == "REPRODUCTION_FAILED" and not bool(self.protocol.get("mission")),
                "measurements": [
                    {"engine": r["tool"], **r["args"], **r["output"]["metrics"], "curve": r["output"]["curve"]}
                    for r in self.results if r["tool"] in agent.ENGINES]}


class State(TypedDict, total=False):
    role: str
    status: str


def run_lab(journal, protocol, planner):
    if journal.latest("topic")[0]:
        from .next_protocol import load_next_protocol
        from .studies import load_study
        journal.verify()
        if load_next_protocol(journal, load_study(journal)) != protocol:
            raise ValueError("Campaign differs from the recorded protocol")
    evidence = Evidence(protocol)
    journal.log("lab_start", {})

    def route(_state):
        evidence.read(journal)
        if evidence.followup:
            journal.log("investigation", evidence.followup)
        role, _, status = evidence.read(journal).route()
        return {"role": role, "status": status or "RUNNING"}

    ifm = planner.endpoint == IFM_ENDPOINT

    def planner_error(role, exc, **details):
        if ifm:
            cause = str(exc) if isinstance(exc, InvalidReply) else type(exc).__name__
            details.update(blocking=True, cause=cause)
        journal.log("planner_error", {"agent": role, "error_type": type(exc).__name__, **details})

    def select(role, options):
        if protocol.get("mission"):
            return agent.record_decision(journal, role, agent.menu(options), "A1", planner.model)
        device_missed = evidence.verdict["reproduction"]["helioloop_device"]["status"] == "missed"
        recovery = evidence.diagnostics and not evidence.verdict["reference_validated"]
        fixed = (role == "debugging" and not device_missed) or (role != "debugging" and recovery)
        if ifm or not fixed:
            try:
                return agent.decide_role(journal, options, evidence.results, protocol, planner, agent=role,
                                    diagnostics=evidence.diagnostics, verdict=evidence.verdict)
            except Exception as exc:
                planner_error(role, exc)
                if ifm or role != "debugging":
                    return None
        return agent.record_decision(journal, role, agent.menu(options), "A1", None)

    def next_action(role):
        current, options, _ = evidence.read(journal).route()
        if current != role:
            raise ValueError("Role cannot act on the current journal state")
        return select(role, options)

    def execute_tool(action, **kwargs):
        print(f"{action['tool']} {action['args']}", flush=True)
        try:
            agent.run_tool(journal, action, protocol, **kwargs)
        except Exception as exc:
            # A committed tool error is retryable. An infrastructure failure
            # outside the tool-call transaction must interrupt the run.
            if agent.key(action) not in evidence.read(journal).failed:
                raise
            print(f"Tool error: {exc}", flush=True)
        return {"status": "RUNNING"}

    def literature(_state):
        action = next_action("literature")
        if action is None:
            return {"status": "BLOCKED"}
        try:
            query = agent.format_query(journal, action, planner)
        except Exception as exc:
            if not ifm:
                raise
            planner_error("literature", exc, phase="query")
            return {"status": "BLOCKED"}
        return execute_tool(action) if query is None else execute_tool(action, query=query)

    def simulation(_state):
        action = next_action("simulation")
        return {"status": "BLOCKED"} if action is None else execute_tool(action)

    def debugging(_state):
        action = next_action("debugging")
        if action is None:
            return {"status": "BLOCKED"}
        row = diagnose(action["args"]["check"], journal.root, protocol, evidence.results)
        journal.log("diagnostic", row)
        return {"status": "RUNNING"}

    def critic(_state):
        snapshot = evidence.read(journal)
        journal.log("critic", snapshot.critic_event())
        print(f"  Efficiency {snapshot.pending['output']['metrics']['pce_pct']:.4f}%", flush=True)
        return {"status": "RUNNING"}

    graph = StateGraph(State)
    graph.add_node("route", route)
    graph.add_node("literature", literature)
    graph.add_node("simulation", simulation)
    graph.add_node("debugging", debugging)
    graph.add_node("critic", critic)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", lambda s: s["role"],
                                {k: k for k in ("literature", "simulation", "debugging", "critic")} | {"finish": END})
    for role in ("literature", "simulation", "debugging", "critic"):
        graph.add_conditional_edges(role, lambda s: "route" if s["status"] == "RUNNING" else END,
                                    {"route": "route", END: END})
    # Each catalog design can require one lookup and two simulations with critic reviews.
    limit = max(4000, 10 * len(protocol.get("catalog", {})) + 100)
    state = graph.compile().invoke({"status": "RUNNING"}, {"recursion_limit": limit})
    report = evidence.read(journal).report(state["status"])
    if "reviewed_topic" in protocol and report["status"] == "TARGET_MET":
        from .finding import search_result
        search_result(journal, protocol, report)
    journal.log("run_status", report)
    staged = journal.root / "result.json.tmp"
    staged.write_text(json.dumps(report, indent=2), encoding="utf-8")
    staged.replace(journal.root / "result.json")
    return report

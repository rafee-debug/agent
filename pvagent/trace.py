"""Verify role routing and the order of handoffs independently of tool execution."""
from . import agent
from .mailbox import ENGINES, assignment


class TeamTrace:
    def __init__(self):
        self.pending = self.decision = self.measurement = self.call = None
        self.failed = set()

    def check(self, n, kind, row, history, checks, protocol):
        if kind == "campaign":
            # An interrupted request can only be abandoned by an explicit resume.
            self.pending = self.decision = self.call = None
            self.failed.clear()
        if kind == "decision":
            if self.measurement or self.pending or self.decision:
                raise ValueError("Planner acted before a worker completed")
            available = (agent.diagnostic_candidates(checks) if row["action"]["tool"] == "diagnose"
                         else [a for a in agent.candidates(history, protocol) if agent.key(a) not in self.failed])
            menu = {f"A{i}": a for i, a in enumerate(available, 1)}
            if menu != row["menu"] or menu.get(row["selected"]) != row["action"]:
                raise ValueError("Planner decision differs from the admissible menu")
            self.decision = row["action"]
        if kind == "role_request":
            action = row["action"]
            if (self.pending or row != assignment(action)
                    or (self.decision and self.decision != action)):
                raise ValueError("Invalid role assignment")
            tool = action["tool"]
            if self.measurement or tool == "evaluate":
                if not self.measurement or action != agent.call("evaluate", result_event=self.measurement[0]):
                    raise ValueError("Missing handoff to critic")
            elif tool == "diagnose":
                if action not in agent.diagnostic_candidates(checks):
                    raise ValueError("Unexpected diagnostic assignment")
            elif tool in {"discover", "index_device"}:
                if action != agent.call(tool) or history:
                    raise ValueError("Invalid discovery request")
            elif (not self.decision and not checks) or action not in agent.candidates(history, protocol):
                raise ValueError("Unexpected tool assignment")
            self.pending, self.decision = action, None
        if kind == "tool_call":
            if self.call or self.pending != row:
                raise ValueError("Unassigned tool call")
            self.call = n
        if kind in {"tool_result", "tool_error"}:
            action = {k: row[k] for k in ("tool", "args")}
            if self.pending != action or self.call != row["call"]:
                raise ValueError("Mismatched worker reply")
            if kind == "tool_error":
                self.failed.add(agent.key(action))
            elif row["tool"] in ENGINES:
                self.measurement = (n, row["call"])
            self.call = self.pending = None
        if kind == "critic":
            if not self.measurement or row["call"] != self.measurement[1] or not self.pending:
                raise ValueError("Unassigned critic reply")
            self.measurement = self.pending = None
        if kind in {"diagnostic", "protocol_proposal"}:
            expected = ([agent.call("diagnose", check=row["check"])] if kind == "diagnostic"
                        else [agent.call("discover"), agent.call("index_device")])
            if self.pending not in expected:
                raise ValueError("Unassigned check or proposal")
            self.pending = None
        if kind == "run_status":
            if any((self.pending, self.decision, self.call, self.measurement)):
                raise ValueError("Unfinished role handoff")
            if (row.get("handoff") == "archivist") != (row["status"] == "TARGET_MET"):
                raise ValueError("Inconsistent archive handoff")

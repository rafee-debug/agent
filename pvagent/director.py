"""Director. All action and termination decisions are projections of SQLite events."""
import json

from . import agent
from .mailbox import ENGINES, assignment, projection


class Director:
    def __init__(self, planner):
        self.planner = planner

    @staticmethod
    def request(journal, action):
        journal.log("role_request", assignment(action))

    def step(self, journal, protocol):
        if protocol is None:
            stage = journal.latest()[1]
            if stage not in ("topic", "source_supplied"):
                raise ValueError("Discovery needs a new topic or published inputs")
            self.request(journal, agent.call("discover" if stage == "topic" else "index_device"))
            return

        # An interruption between the solver and judge must not orphan a measurement.
        result, _, row = journal.latest("tool_result")
        judged = journal.latest("critic", "diagnostic")[0]
        if (result > judged and row["tool"] in ENGINES
                and journal.latest("role_request")[0]):
            self.request(journal, agent.call("evaluate", result_event=result))
            return

        history, checks, verdict = projection(journal, protocol)

        def finish(status, message=""):
            if status == "TARGET_MET":
                if not journal.latest("critic")[2].get("accepted_designs"):
                    raise ValueError("Cannot terminate without an accepting critic event")
            report = {"status": status, "message": message, "scope": protocol["scope"], **verdict,
                      "diagnostics": checks, "human_review_required": status == "REPRODUCTION_FAILED",
                      "measurements": [
                          {"engine": r["tool"], **r["args"], **r["output"]["metrics"],
                           "curve": r["output"]["curve"]} for r in history if r["tool"] in ENGINES]}
            if status == "TARGET_MET":
                report["handoff"] = "archivist"
            journal.log("run_status", report)
            path = journal.root / "result.json"
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
            tmp.replace(path)

        if verdict["accepted_designs"]:
            finish("TARGET_MET")
            return
        failure = agent.reproduction_failure(verdict["reproduction"])
        if failure:
            menu = agent.diagnostic_candidates(checks)
            if not menu:
                finish("REPRODUCTION_FAILED", failure)
                return
            action = menu[0]
            if verdict["reproduction"]["helioloop_device"]["status"] == "missed":
                try:
                    action = agent.decide(journal, menu, history, protocol, self.planner)
                except Exception as exc:
                    journal.log("planner_error", {"phase": "diagnostics", "error_type": type(exc).__name__})
            self.request(journal, action)
            return

        start = journal.latest("campaign", "run_status")[0]
        failed = {agent.key(r) for _, _, r in journal.records("tool_error", after=start)}
        menu = [a for a in agent.candidates(history, protocol, verdict) if agent.key(a) not in failed]
        if checks and not verdict["reference_validated"]:
            for tool in ("solcore", "helioloop_device", "materials"):
                action = next((a for a in menu if a["tool"] == tool), None)
                if action:
                    self.request(journal, action)
                    return
            menu = []
        if not menu:
            finish("BLOCKED" if failed else "SEARCH_EXHAUSTED",
                   "No admissible untried action is available. See logged errors and critic results.")
            return
        try:
            action = agent.decide(journal, menu, history, protocol, self.planner)
        except Exception as exc:
            journal.log("planner_error", {"error_type": type(exc).__name__})
            finish("BLOCKED", "Planner unavailable or invalid output.")
            return
        self.request(journal, action)

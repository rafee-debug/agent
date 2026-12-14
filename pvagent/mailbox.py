"""The single-junction team's durable, single-writer message contract."""
from . import agent
from .critic import result_summary

ENGINES = {"solcore", "helioloop_device"}
ROUTES = {
    "research": {"literature", "citations", "references", "materials", "web", "discover", "index_device"},
    "simulation": ENGINES | {"tandem_reference"},
    "critic": {"evaluate"}, "diagnostics": {"diagnose"}, "archivist": {"archive"},
}


def assignment(action):
    role, = [name for name, tools in ROUTES.items() if action["tool"] in tools]
    return {"sender": "director", "recipient": role, "action": action}


def receive(journal, role):
    _, kind, message = journal.latest()
    if kind != "role_request" or message != assignment(message["action"]) or message["recipient"] != role:
        raise ValueError(f"No valid request for {role}")
    return message["action"]


def projection(journal, protocol):
    """Replay active measurements, discarding both baselines on a verified restart."""
    results, diagnostics = [], []
    cleared = 0
    for n, kind, row in journal.records("tool_result", "diagnostic"):
        if kind == "tool_result":
            results.append(row)
        else:
            agent.record_diagnostic(results, diagnostics, row)
            if row["restart_baseline"]:
                cleared = n
    event, _, verdict = journal.latest("critic")
    if event > cleared:
        verdict.pop("call")
    else:
        # Empty state or legacy, pre-populated journals without role messages.
        verdict = result_summary(results, protocol)
    return results, diagnostics, verdict


def perform(journal, role, protocol):
    action = receive(journal, role)
    results, _, verdict = projection(journal, protocol)
    if action not in agent.candidates(results, protocol, verdict) or verdict["accepted_designs"]:
        raise ValueError(f"Inadmissible {role} tool")
    print(f"{action['tool']} {action['args']}", flush=True)
    try:
        agent.run_tool(journal, action, protocol)
    except Exception:
        # The transport records an error, including its call ID, before returning control.
        if journal.latest()[1] != "tool_error":
            raise
    if journal.latest()[1] not in {"tool_result", "tool_error"}:
        raise ValueError("Worker did not record an outcome")

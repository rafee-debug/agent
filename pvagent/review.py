"""Provenance checks for operator-reviewed and unattended protocol locks."""
import json
import tempfile
from pathlib import Path

from .device_record import bind_device, validate_record
from .discovery import observations, proposal
from .journal import canonical
from .next_protocol import METRICS, load_next_protocol, read_draft
from .physics import LOCK


def submit(journal, topic, inputs, *, mission=None):
    from .discovery import discover
    topic = " ".join(topic.split())
    maximum = 2000 if mission is not None else 500
    if not 3 <= len(topic) <= maximum:
        raise ValueError(f"Enter a topic of 3 to {maximum} characters")
    request = {"question": topic, "inputs": inputs}
    if mission is not None:
        request["mission"] = mission
    if journal.latest()[0]:
        journal.verify()
        if journal.latest("topic")[2] != request or journal.latest("protocol_proposal")[0]:
            raise ValueError("Use a new directory for each question")
    else:
        journal.log("topic", request)
    discover(journal)
    return journal.latest()[2]


def supplemental_record(journal, supplied):
    """Bind a human-supplied simulator project to a retrieved DOI, never to a typed replacement."""
    previous = journal.latest("protocol_proposal")[2]["candidates"]
    choice = supplied["choice"]
    if type(choice) is not int or not 0 <= choice < len(previous) or previous[choice]["model"] == "bundled":
        raise ValueError("Choose a reference needing simulation inputs")
    paper = previous[choice]
    if not supplied["citation"].strip():
        raise ValueError("Identify the publication table or dataset for these inputs")
    data = supplied["device"]
    record = {k: data[k] for k in ("composition", "hill_formula", "device_bias_sign", "project",
                                    "two_diode_SI", "series_resistances_ohm_cm2", "spectrum", "incident_W_m2")}
    record.update(format="pv-device-v1", reference_doi=paper["doi"], title=paper["title"],
                  published=data.get("published", paper["published"]))
    record["designs"] = data.get("designs", [])
    validate_record(record)
    return record


def supplement(journal, *, ticket, choice, citation, device, inputs):
    from .discovery import index_device
    if journal.latest("topic")[2].get("mission"):
        raise ValueError("Autonomous missions use independently retrieved evidence.")
    if journal.verify() != ticket or journal.latest()[1] != "protocol_proposal":
        raise ValueError("Review the latest proposal first")
    if journal.latest("topic")[2]["inputs"] != inputs:
        raise ValueError("Implementation changed since discovery")
    supplied = dict(choice=choice, citation=citation, device=device, proposal_sha256=ticket)
    supplemental_record(journal, supplied)
    journal.log("source_supplied", supplied)
    index_device(journal)
    return journal.latest()[2]


def selection(journal, ticket, choice, draft):
    topics = list(journal.records("topic"))
    proposals = list(journal.records("protocol_proposal"))
    if len(topics) != 1 or not proposals:
        raise ValueError("Expected one topic and a review proposal")
    n, _, review = proposals[-1]
    head = journal.db.execute("SELECT sha FROM events WHERE n=?", (n,)).fetchone()[0]
    if head != ticket or review != proposal(topics[0][2]["question"], observations(journal), mission=topics[0][2].get("mission")):
        raise ValueError("Proposal changed. Review the recorded sources again.")
    if type(choice) is not int or not 0 <= choice < len(review["candidates"]):
        raise ValueError("Select one published reference")
    selected = review["candidates"][choice]
    if not selected["runnable"] or draft["source_doi"] != selected["doi"]:
        raise ValueError("The selected reference has no matching validated inputs")
    if not any(isinstance(paper, dict) and isinstance(paper.get("externalIds"), dict)
               and str(paper["externalIds"].get("DOI")).casefold() == selected["doi"].casefold()
               for _, output in observations(journal) for paper in output.get("papers", [])):
        raise ValueError("Retrieve a matching literature record for the reviewed reference first")
    if draft["target_pct"] <= selected["published"]["pce_pct"]:
        raise ValueError("Choose a screening target above the published reference PCE")
    baseline = json.loads(LOCK.read_bytes())
    if any(draft["absolute_tolerances"][k] > baseline["absolute_tolerances"][k] for k in METRICS):
        raise ValueError("Reviewed tolerances cannot exceed the benchmark limits")
    if selected["model"] == "bundled":
        if (selected["doi"] != baseline["source_doi"] or selected["published"] != baseline["published"]
                or selected["reference_rs"] != baseline["reference_rs_ohm_cm2"]):
            raise ValueError("Reference differs from the bundled device")
        return selected, None
    device = dict(observations(journal))[selected["source_event"]]["devices"][selected["record"]]
    return selected, device["record"]


def confirm(journal, *, approved, ticket, choice, target, tolerances, inputs):
    if approved is not True or journal.latest("topic")[2].get("mission"):
        raise ValueError("Explicit operator confirmation is required for this review path")
    return record_review(journal, "human_confirmation", ticket, choice, target, tolerances, inputs)


def review_automatically(journal, *, choice, target, inputs):
    from .mission import POLICY, choose
    goal = journal.latest("topic")[2]["mission"]
    review = journal.latest("protocol_proposal")[2]
    if (goal["policy"] != POLICY or target != goal["target_pct"]
            or choice != choose(review, goal, observations(journal))):
        raise ValueError("Automatic review differs from the evidence policy or requested target")
    return record_review(journal, "agent_review", journal.verify(), choice, target,
                         review["absolute_tolerances"], inputs)


def record_review(journal, kind, ticket, choice, target, tolerances, inputs):
    if journal.verify() != ticket or journal.latest()[1] != "protocol_proposal":
        raise ValueError("Stale or already confirmed proposal")
    if journal.latest("topic")[2]["inputs"] != inputs:
        raise ValueError("Implementation changed since discovery")
    options = journal.latest()[2]["candidates"]
    if type(choice) is not int or not 0 <= choice < len(options):
        raise ValueError("Unknown proposal")
    draft = read_draft(dict(source_doi=options[choice]["doi"], target_pct=target,
                            absolute_tolerances=tolerances))
    selected, device = selection(journal, ticket, choice, draft)
    files = {}
    if device:
        path = journal.root / "inputs/reviewed-project.json"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(canonical(device["project"]).encode())
        paths = [path]
        for i, item in enumerate(device.get("designs", []), 1):
            alt = path.with_name(f"alternative-{i}.json")
            alt.write_bytes(canonical(item["project"]).encode())
            paths.append(alt)
        files = journal.hashes(paths)
    journal.log(kind, {"approved": True, "proposal_sha256": ticket, "choice": choice,
                                       "draft": draft, "source_event": selected["source_event"], "files": files})
    lock_review(journal, draft)


def lock_review(journal, draft):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "reviewed.json"
        path.write_bytes(canonical(draft).encode())
        load_next_protocol(journal, json.loads(LOCK.read_bytes()), path)


def reviewed_protocol(journal, protocol):
    confirmations = list(journal.records("human_confirmation", "agent_review"))
    locks = list(journal.records("next_protocol_lock"))
    if len(confirmations) != 1 or len(locks) != 1:
        raise ValueError("The topic requires one recorded review and protocol lock")
    n, kind, approval = confirmations[0]
    proposal_n = journal.latest("protocol_proposal")[0]
    if (approval["approved"] is not True or n != proposal_n + 1 or locks[0][0] != n + 1
            or any(i <= locks[0][0] for i, _, _ in journal.records(
                "campaign", "manifest", "tool_call", "tool_result", "decision", "critic", "diagnostic", "run_status"))):
        raise ValueError("Campaign preceded protocol review")
    draft = approval["draft"]
    topic = journal.latest("topic")[2]
    goal = topic.get("mission")
    if goal:
        from .mission import POLICY, choose, request
        if (kind != "agent_review" or goal != request(topic["question"], goal["target_pct"])
                or goal["policy"] != POLICY or draft["target_pct"] != goal["target_pct"]
                or approval["choice"] != choose(journal.latest("protocol_proposal")[2],
                                               goal, observations(journal))):
            raise ValueError("Automatic review violates the recorded mission policy")
        protocol = {**protocol, "mission": goal}
    elif kind != "human_confirmation":
        raise ValueError("An operator-reviewed topic requires operator approval")
    if (journal.root / "inputs/next-protocol.json").read_bytes() != canonical(draft).encode():
        raise ValueError("Locked protocol differs from human confirmation")
    selected, device = selection(journal, approval["proposal_sha256"], approval["choice"], draft)
    if selected["source_event"] != approval["source_event"]:
        raise ValueError("Changed research provenance")
    protocol = {**protocol, "reviewed_topic": journal.latest("topic")[2]["question"]}
    if device:
        path = journal.root / "inputs/reviewed-project.json"
        if path.read_bytes() != canonical(device["project"]).encode():
            raise ValueError("Native project differs from approved data")
        return bind_device(protocol, device, path, selected["published"])
    return protocol


def protect_intake(journal, args, inputs):
    """Run before any study loader can create a new lock or stage unrelated data."""
    topic = journal.latest("topic")[2]
    if not topic:
        return
    if (args.command not in {"verify", "run", "mission"} or getattr(args, "study", None)
            or getattr(args, "next_protocol", None) or not (journal.latest("human_confirmation")[0] or journal.latest("agent_review")[0])
            or not journal.latest("next_protocol_lock")[0] or (journal.root / "inputs/study.json").exists()):
        raise ValueError("A recorded review and protocol lock are required before running the topic")
    if topic["inputs"] != inputs:
        raise ValueError("Implementation changed since the topic was submitted")
    journal.verify()

"""Run or independently replay the locked photovoltaic campaign."""
import argparse
import hashlib
import importlib.metadata as md
import json
import os
import platform
import sys
import tempfile
from pathlib import Path

import numpy as np
from filelock import FileLock

from .agent import SIMULATION_TOOLS, menu, query_options, run, run_tool
from .diagnostics import CONTROLS, SAMPLES, diagnose
from .planner import IFM_ENDPOINT, IFM_MODEL, Planner
from .journal import SINGLE_REPLAY_REVISIONS, Journal, verify_historical
from .lab import Evidence
from .next_protocol import load_next_protocol
from .physics import LOCK, ROOT, check_inputs, digest, operating_points
from .studies import load_study


def manifest():
    files = sorted((ROOT/"pvagent").glob("*.py")) + [LOCK] + sorted((ROOT/"reference").glob("*"))
    files += sorted((ROOT/"pvagent/device_simulator").glob("*.py"))
    engine = sorted((ROOT/"device_simulator/helioloop_device").glob("*.py"))
    engine.extend((*CONTROLS, SAMPLES))
    # Git may check out these Python sources with platform-specific newlines.
    engine_inputs = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_text(encoding="utf-8").encode()).hexdigest() for p in engine}
    return {"inputs": {p.relative_to(ROOT).as_posix(): digest(p) for p in files} | engine_inputs,
            "python": sys.version, "platform": platform.platform(),
            "packages": {d.metadata["Name"]: d.version for d in md.distributions()}}


def verify_curve(journal, row, protocol):
    path = journal.root/row["output"]["curve"]
    if row["output"]["curve"] not in row["files"]:
        raise ValueError("Curve missing from journal file hashes")
    curve = np.loadtxt(path, delimiter=",", skiprows=1).T
    if "next_protocol_sha256" in protocol and "catalog" in protocol:
        from .device_record import check_inputs_used
        check_inputs_used(row, path, protocol["catalog"][row["args"]["case"]])
    if row["tool"] == "helioloop_device":
        native = json.loads((path.parent/"native.json").read_bytes())
        sign = row["output"]["bias_sign"]
        raw = np.array([np.asarray(native["terminal_voltage_V"])*sign,
                        np.asarray(native["current_density_A_cm2"])*(-1000*sign)])
        if not np.allclose(raw, curve, atol=1e-12, rtol=0):
            raise ValueError("Device export differs from normalized J-V curve")
    metrics = operating_points(*curve, incident=protocol["incident_W_m2"])
    for k, value in metrics.items():
        if not abs(value - row["output"]["metrics"][k]) <= 1e-9:
            raise ValueError(f"Independent replay disagrees on {k}")
    row["output"]["metrics"] = metrics


def verify(journal, protocol):
    head = journal.verify()
    evidence = Evidence(protocol)
    lab_started = blocked = False
    selected = query = active_call = saved = None
    for n, _, kind, row, *_ in journal.events():
        if evidence.followup and kind in {"decision", "tool_call", "diagnostic", "run_status", "critic"}:
            raise ValueError("Missing evidence-based investigation")
        if kind == "manifest" and row["inputs"] != manifest()["inputs"]:
            raise ValueError("Implementation or reference changed since this run")
        if "reviewed_topic" in protocol:
            expected = (IFM_ENDPOINT, IFM_MODEL)
            if protocol.get("mission"):
                from .mission import ENDPOINT, POLICY
                expected = (ENDPOINT, POLICY)
            if kind == "campaign" and (row["endpoint"], row["model"]) != expected:
                raise ValueError("Unexpected topic planner")
            if kind == "decision" and (row["model"] != expected[1] or (
                    protocol.get("mission") and row["selected"] != "A1")):
                raise ValueError("Unexpected decision model or policy")
        if kind == "lab_start":
            lab_started, blocked = True, False
            selected = query = active_call = None
        if kind == "planner_error" and lab_started:
            role, _, _ = evidence.route()
            if blocked:
                raise ValueError("Planner retried without restarting the lab")
            if row.get("blocking"):
                if role not in {"literature", "simulation", "debugging"} or row["agent"] != role or active_call is not None:
                    raise ValueError("Unexpected blocking planner error")
                if row.get("phase") == "query":
                    if role != "literature" or not selected or not query_options(selected) or query is not None:
                        raise ValueError("No pending query to abandon")
                    selected = None  # No tool call was made. Resume from the same evidence.
                blocked = True
            else:
                blocked = row.get("agent") == role and role in {"literature", "simulation"} and "phase" not in row
        if kind == "decision":
            role, options, _ = evidence.route()
            choices = menu(options)
            if (not lab_started or blocked or selected is not None or active_call is not None
                    or row["agent"] != role or row["menu"] != choices
                    or not choices or choices.get(row["selected"]) != row["action"]):
                raise ValueError("Decision outside the role's admissible menu")
            selected, query = row["action"], None
        if kind == "query_format":
            if (selected is None or query is not None or row["agent"] != "literature" or selected != row["action"]
                    or query_options(selected).get(row["selected"]) != row["query"] or row["query"] is None):
                raise ValueError("Query format outside the selected lookup")
            query = row["query"]
        if kind == "tool_call":
            if active_call is not None or (lab_started and (
                    row != selected or row["tool"] == "diagnose" or bool(query_options(row)) != (query is not None))):
                raise ValueError("Tool call without a matching role decision")
            active_call = (n, row)
            selected = query = None
        if kind in {"tool_result", "tool_error"}:
            action = {k: row[k] for k in ("tool", "args")}
            if active_call != (row["call"], action):
                raise ValueError("Tool result without a matching call")
            active_call = None
            if kind == "tool_result" and row["tool"] in SIMULATION_TOOLS:
                verify_curve(journal, row, protocol)
        if kind == "diagnostic":
            role, options, _ = evidence.route()
            action = {"tool": "diagnose", "args": {"check": row["check"]}}
            if (role != "debugging" or action != selected or action not in options
                    or row != diagnose(row["check"], journal.root, protocol, evidence.results)):
                raise ValueError("Unexpected diagnostic or inconsistent observation")
            selected = None
        if kind == "run_status":
            if active_call is not None or selected is not None:
                raise ValueError("Campaign ended with an unfinished action")
            if row["status"] == "REFERENCE_ONLY":
                if (lab_started or len(evidence.results) != 1 or evidence.results[0]["tool"] != "tandem_reference"
                        or row["output"] != evidence.results[0]["output"]):
                    raise ValueError("Reference study evidence mismatch")
            else:
                _, _, status = evidence.route()
                if blocked:
                    status = "BLOCKED"
                if not lab_started or status is None or row != evidence.report(status):
                    raise ValueError("Inconsistent campaign status or incomplete diagnostics")
            saved = row
        evidence.apply(kind, row)
    if saved is None or kind != "run_status":
        raise ValueError("Incomplete run")
    if json.loads((journal.root/"result.json").read_bytes()) != saved:
        raise ValueError("Summary file differs from the logged status")
    return {"verified": True, "journal_head": head, "status": saved["status"],
            "accepted_designs": evidence.verdict["accepted_designs"], "tool_results": len(evidence.results)}


def main(*, on_event=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "verify", "archive", "lookup", "reference-tandem", "discover", "mission"):
        p = sub.add_parser(name)
        p.add_argument("--run-dir", required=True, type=Path)
        if name in {"discover", "mission"}:
            p.add_argument("--topic", required=True)
        if name == "mission":
            p.add_argument("--target-pce", required=True, type=float)
        if name == "archive":
            p.add_argument("--output", type=Path, help="New ZIP path (default: <run-dir>.zip)")
        if name == "run":
            p.add_argument("--study", type=Path, help="Optional preregistered candidate catalog JSON")
            p.add_argument("--study-sha256", help="Hash of the frozen catalog including source deck hashes")
            p.add_argument("--next-protocol", type=Path, help="Settings for a fresh bundled-device run")
        if name == "lookup":
            p.add_argument("provider", choices=["arxiv", "semantic_scholar", "nomad", "web", "citations", "references"])
            p.add_argument("query")
    args = parser.parse_args()
    try:
        if args.command == "mission":
            from .mission import EvidencePlanner
            planner = EvidencePlanner()
        else:
            planner = Planner.from_env() if args.command == "run" else None
    except ValueError as exc:
        parser.error(str(exc))
    check_inputs()
    if args.command in {"verify", "archive"} and not (args.run_dir/"journal.sqlite3").is_file():
        parser.error("Run journal missing")
    if args.command == "archive":
        from .archive import archive
        try:
            report = archive(args.run_dir, args.output, manifest()["inputs"])
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        print(json.dumps(report, indent=2))
        return 0
    if args.command == "verify":
        journal = Journal(args.run_dir)
        try:
            recorded = next((p["inputs"] for _, _, k, p, *_ in journal.events() if k == "manifest"), None)
        finally:
            journal.db.close()
        if recorded:
            historical = {
                **SINGLE_REPLAY_REVISIONS,
                "31a2f8b72b93948f42e43b5615a5659fb7097a1e02c562ec44eb3d2fb4c7521b": "2e2fe411b03d45a3d998d5c728176eeb2e5d63df",
                "ea9e0d042b016558cacae0e292628bf119764de8bc36b46d39a99ddf378c1d3b": "d197fc493968705d29244405b297368726416938",
                "0f6900014c06285beccbcb41b57d6178d2bba6fe5925cf4bf62a66600eb16358": "207cf564d37ae6ad3fae58dabca4ad858a4ac525",
                "0ff50830d176e48cca7f181c6dbdfd76bb9444f09387a5203df10d131efba257":
                    "a32a3f9f71cd460eb10bdba863191c035471718a",
                "9c2db3222c5b5bfd94009538a534e7343422f1a8d4eeaa416029b0c8ec7574ab":
                    "a4afac611f8884301ba1522815784936c6662071",
            }
            revision = historical.get(recorded.get("pvagent/__main__.py"))
            if revision:
                return verify_historical(args.run_dir, "single", revision)
    args.run_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(str(args.run_dir/".run.lock"), timeout=1):
        j = Journal(args.run_dir, on_event=on_event)
        try:
            from .review import protect_intake, submit
            if args.command == "discover":
                report = submit(j, args.topic, manifest()["inputs"])
                print(json.dumps(report, indent=2))
                return 0
            if args.command == "mission":
                from .mission import prepare
                if prepare(j, args.topic, args.target_pce, manifest()["inputs"]) is None:
                    print(json.dumps(j.latest("mission_status")[2], indent=2))
                    return 2
            if j.latest("topic")[0]:
                protect_intake(j, args, manifest()["inputs"])
                if args.command == "run" and j.latest("topic")[2].get("mission"):
                    parser.error("Resume autonomous research with the mission command")
                if args.command == "run" and (planner.endpoint, planner.model) != (IFM_ENDPOINT, IFM_MODEL):
                    parser.error("Reviewed topics require the approved IFM endpoint and model")
            protocol = load_study(j, getattr(args, "study", None), getattr(args, "study_sha256", None))
            if args.command in {"run", "verify", "mission"}:
                protocol = load_next_protocol(j, protocol, getattr(args, "next_protocol", None))
            if args.command == "verify":
                report = verify(j, protocol)
            else:
                old = next((p for _,_,k,p,*_ in j.events() if k == "manifest"), None)
                now = manifest()
                if old and (old != now or not j.verify()):
                    raise ValueError("Run environment has changed. Start a new run directory.")
                if not old:
                    j.log("manifest", now)
                if args.command == "reference-tandem":
                    if any(k in {"campaign", "lookup_session", "tool_result"} for _,_,k,*_ in j.events()):
                        parser.error("Use a fresh directory for a reference-only calculation")
                    with tempfile.TemporaryDirectory(prefix="pvconfig_") as tmp:
                        os.environ["SOLCORE_USER_DATA"] = tmp
                        os.environ["MPLCONFIGDIR"] = tmp
                        row = run_tool(j, {"tool":"tandem_reference","args":{}}, protocol)
                    report = {"status":"REFERENCE_ONLY", "output":row["output"]}
                    j.log("run_status", report)
                    (j.root/"result.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
                elif args.command == "lookup":
                    if any(k == "campaign" for _,_,k,*_ in j.events()):
                        parser.error("Use a separate run directory for ad hoc lookups")
                    j.log("lookup_session", {})
                    tool = {"arxiv":"literature","semantic_scholar":"literature",
                            "nomad":"materials","web":"web","citations":"citations","references":"references"}[args.provider]
                    kw = {"formula": args.query} if tool == "materials" else {"query": args.query}
                    if tool in ("citations", "references"):
                        kw = {"doi": args.query}
                    if tool == "literature":
                        kw["provider"] = args.provider
                    report = run_tool(j, {"tool":tool,"args":kw}, protocol)["output"]
                else:
                    if any(k == "lookup_session" or (k == "run_status" and p["status"] == "REFERENCE_ONLY")
                           for _,_,k,p,*_ in j.events()):
                        parser.error("Use a separate run directory for the campaign")
                    for _, _, kind, previous, *_ in j.events():
                        if kind == "campaign" and IFM_ENDPOINT in (previous["endpoint"], planner.endpoint):
                            if (previous["endpoint"], previous["model"]) != (planner.endpoint, planner.model):
                                parser.error("Resume with the original IFM endpoint and model or start a new run.")
                    if j.latest("topic")[0] and j.latest()[1] == "run_status" and j.latest()[2]["status"] != "BLOCKED":
                        if args.command == "mission" and not (j.root / "result.json").is_file():
                            (j.root / "result.json").write_text(json.dumps(j.latest()[2]), encoding="utf-8")
                        report = verify(j, protocol)
                        from .finding import write_finding
                        write_finding(j, protocol)
                        if report["status"] == "TARGET_MET":
                            from .archivist import export_topic
                            export_topic(j)
                        print(json.dumps(report, indent=2))
                        return 0 if report["status"] == "TARGET_MET" else 2
                    if not any(kind == "lab_start" for _, _, kind, *_ in j.events()):
                        try:
                            planner.check_endpoint(j)
                        except ValueError as exc:
                            parser.error(str(exc))
                    j.log("campaign", {"model": planner.model,"endpoint": planner.endpoint,
                                      "secondary_engine": "helioloop_device", "protocol_hash": digest(LOCK),
                                      "study_sha256": protocol.get("study_sha256"),
                                      "next_protocol_sha256": protocol.get("next_protocol_sha256"),
                                      "local_model_sha256": {k: digest(os.environ[k]) for k in
                                          ("PV_MODEL_FILE", "PV_SERVER_FILE") if os.getenv(k)}})
                    with tempfile.TemporaryDirectory(prefix="pvconfig_") as tmp:
                        os.environ["SOLCORE_USER_DATA"] = tmp
                        os.environ["MPLCONFIGDIR"] = tmp
                        report = run(j, protocol, planner)
                    if j.latest("topic")[0]:
                        from .finding import write_finding
                        write_finding(j, protocol)
                    if j.latest("topic")[0] and report["status"] == "TARGET_MET":
                        from .archivist import export_topic
                        export_topic(j)
            print(json.dumps(report, indent=2))
            return 0 if args.command not in {"run", "mission"} or report["status"] == "TARGET_MET" else 2
        finally:
            j.db.close()


if __name__ == "__main__":
    raise SystemExit(main())


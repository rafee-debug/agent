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

from .agent import (candidates, diagnostic_candidates, record_diagnostic,
                    reproduction_failure, run, run_tool)
from .critic import result_summary
from .diagnostics import CONTROLS, SAMPLES, diagnose
from .planner import FixedPicker, Planner
from .journal import (ARCHIVE_CLI, ARCHIVE_REVISION, DEVICE_CLI, DEVICE_REVISION,
                      Journal, verify_historical)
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


def verify(journal, protocol):
    from .trace import TeamTrace
    head = journal.verify()
    history = []
    diagnostics = []
    saved = None
    team = journal.latest("role_request")[0] or journal.latest("campaign")[2].get("team_version")
    trace = TeamTrace() if team else None
    for n, _, kind, row, *_ in journal.events():
        if trace:
            trace.check(n, kind, row, history, diagnostics, protocol)
        if kind == "manifest" and row["inputs"] != manifest()["inputs"]:
            raise ValueError("Implementation or reference changed since this run")
        if kind == "tool_result":
            if row["tool"] in {"solcore", "helioloop_device", "tandem_reference"}:
                if row["tool"] != "tandem_reference" and {k: row[k] for k in ("tool","args")} not in candidates(history, protocol):
                    raise ValueError("Simulation preceded its evidence or validation gate")
                path = journal.root/row["output"]["curve"]
                if "next_protocol_sha256" in protocol and "catalog" in protocol and row["tool"] != "tandem_reference":
                    from .device_record import check_inputs_used
                    check_inputs_used(row, path, protocol["catalog"][row["args"]["case"]])
                curve = np.loadtxt(path, delimiter=",", skiprows=1).T
                if row["tool"] == "helioloop_device":
                    native = json.loads((path.parent/"native.json").read_bytes())
                    sign = row["output"]["bias_sign"]
                    raw = np.array([np.asarray(native["terminal_voltage_V"])*sign,
                                    np.asarray(native["current_density_A_cm2"])*(-1000*sign)])
                    if not np.allclose(raw, curve, atol=1e-12, rtol=0):
                        raise ValueError("Device export differs from normalized J-V curve")
                metrics = operating_points(*curve, incident=protocol["incident_W_m2"])
                for k, v in metrics.items():
                    if abs(v-row["output"]["metrics"][k]) > 1e-9:
                        raise ValueError(f"Independent replay disagrees on {k}")
                row["output"]["metrics"] = metrics
            history.append(row)
        if kind == "critic" and {k:v for k,v in row.items() if k != "call"} != result_summary(history, protocol):
            raise ValueError("Archived critic decision differs from replay")
        if kind == "diagnostic":
            menu = diagnostic_candidates(diagnostics)
            if (not reproduction_failure(result_summary(history, protocol)["reproduction"])
                    or not menu or row != diagnose(menu[0]["args"]["check"], journal.root, protocol, history)):
                raise ValueError("Unexpected diagnostic or inconsistent observation")
            record_diagnostic(history, diagnostics, row)
        if kind == "run_status":
            if row["status"] != "REFERENCE_ONLY":
                verdict = result_summary(history, protocol)
                missed = bool(reproduction_failure(verdict["reproduction"]))
                if (row.get("diagnostics", []) != diagnostics
                        or missed != (row["status"] == "REPRODUCTION_FAILED")
                        or (missed and diagnostic_candidates(diagnostics))
                        or any(row[k] != v for k, v in verdict.items())):
                    raise ValueError("Inconsistent baseline status or incomplete diagnostics")
            saved = row
    verdict = result_summary(history, protocol)
    if saved and saved["status"] == "REFERENCE_ONLY":
        if len(history) != 1 or history[0]["tool"] != "tandem_reference" or saved["output"] != history[0]["output"]:
            raise ValueError("Reference study evidence mismatch")
    if saved is None or bool(verdict["accepted_designs"]) != (saved["status"] == "TARGET_MET"):
        raise ValueError("Incomplete run or inconsistent completion claim")
    if json.loads((journal.root/"result.json").read_bytes()) != saved:
        raise ValueError("Summary file differs from the logged status")
    return {"verified": True, "journal_head": head, "status": saved["status"],
            "accepted_designs": verdict["accepted_designs"], "tool_results": len(history)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "discover", "verify", "archive", "lookup", "reference-tandem"):
        p = sub.add_parser(name)
        p.add_argument("--run-dir", required=True, type=Path)
        if name == "archive":
            p.add_argument("--output", type=Path, help="New ZIP path (default: <run-dir>.zip)")
        if name == "discover":
            p.add_argument("--topic", required=True, help="Research question for human review")
        if name == "run":
            p.add_argument("--study", type=Path, help="Optional preregistered candidate catalog JSON")
            p.add_argument("--study-sha256", help="Hash of the frozen catalog including source deck hashes")
            p.add_argument("--next-protocol", type=Path, help="Settings for a fresh bundled-device run")
        if name == "lookup":
            p.add_argument("provider", choices=["arxiv", "semantic_scholar", "nomad", "web", "citations", "references"])
            p.add_argument("query")
    args = parser.parse_args()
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
                DEVICE_CLI: DEVICE_REVISION,
                ARCHIVE_CLI: ARCHIVE_REVISION,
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
        j = Journal(args.run_dir)
        try:
            from .review import protect_intake, submit
            if args.command == "discover":
                try:
                    proposal = submit(j, args.topic, manifest()["inputs"])
                except ValueError as exc:
                    parser.error(str(exc))
                print(json.dumps(proposal, indent=2))
                return 0
            topic = j.latest("topic")[0]
            if topic:
                try:
                    protect_intake(j, args, manifest()["inputs"])
                except ValueError as exc:
                    parser.error(str(exc))
            if args.command == "run":
                if j.latest()[1] == "run_status" and j.latest()[2].get("handoff") == "archivist":
                    from .archivist import Archivist
                    Archivist().step(j, None)
                    print(json.dumps(j.latest()[2], indent=2))
                    return 0
                try:
                    keys = ("LLM_API_URL", "LLM_MODEL_NAME", "LLM_API_KEY")
                    planner = FixedPicker() if topic and not any(os.getenv(k) for k in keys) else Planner.from_env()
                except ValueError as exc:
                    parser.error(str(exc))
            protocol = load_study(j, getattr(args, "study", None), getattr(args, "study_sha256", None))
            if args.command in {"run", "verify"}:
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
                    try:
                        planner.check_endpoint(j)
                    except ValueError as exc:
                        parser.error(str(exc))
                    j.log("campaign", {"model": planner.model,"endpoint": planner.endpoint,
                                      "auto_archive": True, "team_version": 1,
                                      "secondary_engine": "helioloop_device", "protocol_hash": digest(LOCK),
                                      "study_sha256": protocol.get("study_sha256"),
                                      "next_protocol_sha256": protocol.get("next_protocol_sha256"),
                                      "local_model_sha256": {k: digest(os.environ[k]) for k in
                                          ("PV_MODEL_FILE", "PV_SERVER_FILE") if os.getenv(k)}})
                    with tempfile.TemporaryDirectory(prefix="pvconfig_") as tmp:
                        os.environ["SOLCORE_USER_DATA"] = tmp
                        os.environ["MPLCONFIGDIR"] = tmp
                        report = run(j, protocol, planner)
            print(json.dumps(report, indent=2))
            return 0 if args.command != "run" or report["status"] == "TARGET_MET" else 2
        finally:
            j.db.close()


if __name__ == "__main__":
    raise SystemExit(main())


"""Command line interface.

    pvagent target                         show the locked target
    pvagent gate status | run G3 | run all show or run phase gates
    pvagent run --objective screening      run a campaign (language model or script)
    pvagent step --run DIR --tool ...      take one operator-chosen action in a campaign
    pvagent scaps-ingest --run DIR ...     ingest SCAPS-1D results for a prepared candidate
    pvagent audit | replay | report        check, re-execute or re-render a recorded run
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import warnings
from pathlib import Path


def _print(payload) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))


def cmd_target(args) -> int:
    from .locks import load_locks

    locks = load_locks()
    target = locks.target
    _print({
        "target_id": target["target_id"], "revision": target.get("revision", 1), "sha256": locks.target_sha256,
        "statement": target["statement"], "primary_criterion": target["primary_criterion"],
        "design_space": target["design_space"], "cross_validation": target["cross_validation"]["confirmation_rule"],
        "budget": target["budget"], "claim_label": target["claim_label"],
    })
    return 0


def cmd_gate(args) -> int:
    from . import gates

    if args.action == "status":
        status = gates.load_status()
        current = gates.passed_gates()
        for gate in gates.GATES:
            entry = status.get(gate)
            state = "not run" if entry is None else entry["status"]
            if entry and entry["status"] == "passed" and gate not in current:
                state = "stale (locked files changed)"
            detail = (entry or {}).get("detail") or ""
            print(f"{gate}  {state:<10}  {gates.TITLES[gate]}{'  - ' + detail if detail else ''}")
        return 0
    if args.action == "recheck":
        if args.gate != "G5" or not args.run:
            print("recheck is for G5 with --run <screening run directory>", file=sys.stderr)
            return 2
        entry = gates.recheck_g5(Path(args.run))
        _print({k: entry[k] for k in ("gate", "status", "detail", "checks")})
        return 0 if entry["status"] == "passed" else 1
    names = list(gates.GATES) if args.gate == "all" else [args.gate]
    code = 0
    for gate in names:
        entry = gates.run_gate(gate, model_name=args.model)
        print(f"{gate} {entry['status'].upper()}: {entry['title']}" + (f" - {entry['detail']}" if entry.get("detail") else ""))
        for check in entry["checks"]:
            print(f"   [{'ok' if check['passed'] else 'FAIL'}] {check['check']}: {check['detail']}")
        for note in entry.get("notes", []):
            print(f"   note: {note}")
        if entry["status"] != "passed":
            code = 1
            if args.gate == "all":
                print("stopping: later gates require this one")
                break
    return code


def _policy(args):
    from .agent.policy import LLMPolicy, ScriptedPolicy, make_chat_model

    if args.script:
        steps = json.loads(Path(args.script).read_text())
        return ScriptedPolicy(steps, label=f"scripted ({Path(args.script).name})")
    return LLMPolicy(make_chat_model(args.model))


def _summary(state: dict, run_dir: Path) -> dict:
    return {"run_dir": str(run_dir), "status": state["verdict"]["status"], "reason": state["verdict"]["reason"],
            "stop_reason": state["stop_reason"], "steps": state["step"], "report": str(run_dir / "report.md")}


def cmd_run(args) -> int:
    from . import gates
    from .agent.campaign import Campaign, new_run_dir
    from .agent.objectives import make_objective
    from .locks import load_locks

    locks = load_locks()
    objective = make_objective(args.objective, locks, max_steps=args.max_steps)
    run_dir = Path(args.run_dir) if args.run_dir else new_run_dir(args.objective)
    campaign = Campaign(objective, _policy(args), run_dir, locks=locks, gates_passed=gates.passed_gates(locks),
                        allow_gate_override=args.dry_run_without_gates)
    state = campaign.run()
    _print(_summary(state, run_dir))
    return 0 if state["verdict"]["target_met"] else 1


def _one_step(run_dir: Path, action: dict, objective_name: str | None, dry_run: bool = False) -> dict:
    from . import gates
    from .agent.campaign import Campaign
    from .agent.objectives import make_objective
    from .agent.policy import ScriptedPolicy
    from .agent.report import write_report
    from .locks import load_locks

    locks = load_locks()
    policy = ScriptedPolicy([action], label="operator")
    if (run_dir / "ledger.jsonl").exists():
        campaign = Campaign.resume(run_dir, policy, locks=locks, gates_passed=gates.passed_gates(locks))
    else:
        if not objective_name:
            raise SystemExit("a new run needs --objective")
        run_dir.mkdir(parents=True, exist_ok=True)
        campaign = Campaign(make_objective(objective_name, locks), policy, run_dir, locks=locks,
                            gates_passed=gates.passed_gates(locks), allow_gate_override=dry_run)
    state = campaign.run(max_new_steps=1)
    if state["stop_reason"] == "paused":
        write_report(campaign, state)
    return state


def cmd_step(args) -> int:
    run_dir = Path(args.run)
    state = _one_step(run_dir, {"tool": args.tool, "args": json.loads(args.args)}, args.objective, args.dry_run_without_gates)
    last = state["history"][-1]
    _print({"step": last["step"], "tool": last["tool"], "ok": last["ok"], "result": json.loads(last["result_text"]) if last["result_text"].endswith("}") else last["result_text"],
            "benchmark": {"status": state["verdict"]["status"], "reason": state["verdict"]["reason"], "next_required": state["verdict"].get("next_required")},
            "stop_reason": state["stop_reason"]})
    return 0


def cmd_scaps_ingest(args) -> int:
    action = {"tool": "scaps_cross_validation", "args": {
        "rationale": "Ingest SCAPS-1D results supplied by the operator.", "action": "ingest", "record_id": args.record,
        "top_iv_file": args.top, "bottom_iv_file": args.bottom}}
    state = _one_step(Path(args.run), action, None)
    _print({"result": json.loads(state["history"][-1]["result_text"]),
            "benchmark": {"status": state["verdict"]["status"], "reason": state["verdict"]["reason"]}})
    return 0 if state["verdict"]["status"] == "CROSS_VALIDATED" else 1


def cmd_audit(args) -> int:
    from .agent.audit import audit_run

    result = audit_run(Path(args.run), require_lookup_first=not args.allow_simulation_first)
    for check in result["checks"]:
        print(f"[{'ok' if check['passed'] else 'FAIL'}] {check['check']}: {check['detail']}")
    print("AUDIT PASSED" if result["passed"] else "AUDIT FAILED")
    return 0 if result["passed"] else 1


def cmd_replay(args) -> int:
    from .agent.audit import replay_simulations

    with tempfile.TemporaryDirectory() as scratch:
        result = replay_simulations(Path(args.run), Path(scratch))
    _print(result)
    return 0 if result["all_identical"] else 1


def cmd_prompt(args) -> int:
    from .agent.policy import load_system_prompt

    print(load_system_prompt())
    return 0


def cmd_tools(args) -> int:
    from .tools.registry import tool_schemas

    _print(tool_schemas())
    return 0


def main(argv: list[str] | None = None) -> int:
    warnings.filterwarnings("ignore")
    parser = argparse.ArgumentParser(prog="pvagent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("target", help="show the locked target").set_defaults(func=cmd_target)
    sub.add_parser("prompt", help="print the system prompt").set_defaults(func=cmd_prompt)
    sub.add_parser("tools", help="print the tool schemas given to the model").set_defaults(func=cmd_tools)

    gate = sub.add_parser("gate", help="phase gates")
    gate.add_argument("action", choices=["status", "run", "recheck"])
    gate.add_argument("gate", nargs="?", default="all", help="G0..G5 or all")
    gate.add_argument("--model", help="provider:model for G4 and G5 (or set PVAGENT_MODEL)")
    gate.add_argument("--run", help="run directory, for recheck G5")
    gate.set_defaults(func=cmd_gate)

    run = sub.add_parser("run", help="run a campaign")
    run.add_argument("--objective", required=True, choices=["lookup", "reproduction", "screening"])
    run.add_argument("--model", help="provider:model (or set PVAGENT_MODEL)")
    run.add_argument("--script", help="JSON list of {tool, args}: run this script instead of a language model")
    run.add_argument("--max-steps", type=int)
    run.add_argument("--run-dir")
    run.add_argument("--dry-run-without-gates", action="store_true", help="allow candidate runs before G3; none of them can count")
    run.set_defaults(func=cmd_run)

    step = sub.add_parser("step", help="take one operator-chosen action")
    step.add_argument("--run", required=True, help="run directory (created if new)")
    step.add_argument("--objective", choices=["lookup", "reproduction", "screening"], help="needed for a new run")
    step.add_argument("--tool", required=True)
    step.add_argument("--args", required=True, help="JSON object of tool arguments")
    step.add_argument("--dry-run-without-gates", action="store_true")
    step.set_defaults(func=cmd_step)

    ingest = sub.add_parser("scaps-ingest", help="ingest SCAPS-1D .iv results for a prepared candidate")
    ingest.add_argument("--run", required=True)
    ingest.add_argument("--record", required=True)
    ingest.add_argument("--top")
    ingest.add_argument("--bottom")
    ingest.set_defaults(func=cmd_scaps_ingest)

    audit = sub.add_parser("audit", help="check a recorded run against the protocol")
    audit.add_argument("--run", required=True)
    audit.add_argument("--allow-simulation-first", action="store_true")
    audit.set_defaults(func=cmd_audit)

    replay = sub.add_parser("replay", help="re-execute the simulations of a recorded run and compare")
    replay.add_argument("--run", required=True)
    replay.set_defaults(func=cmd_replay)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

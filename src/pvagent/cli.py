"""Command line interface.

    pvagent target                         show the locked target
    pvagent gate status | run G3 | run all show or run phase gates
    pvagent gate recheck G4 --run DIR      evaluate G4 or G5 on a recorded model-driven run
    pvagent run --objective screening      run a campaign (language model or script)
    pvagent session --objective ...        open a run for a tool-calling agent session to drive
    pvagent step --run DIR --tool ...      take one action in a campaign (operator or agent session)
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
        if args.gate not in ("G4", "G5") or not args.run:
            print("recheck is for G4 or G5 with --run <directory of a recorded model-driven run>", file=sys.stderr)
            return 2
        entry = gates.recheck(args.gate, Path(args.run))
        _print({k: entry.get(k) for k in ("gate", "status", "detail", "policy", "transport", "checks", "attempts")})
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
    if (run_dir / "ledger.jsonl").exists():
        raise SystemExit(f"{run_dir} already holds a run; choose a new directory")
    campaign = Campaign(objective, _policy(args), run_dir, locks=locks, gates_passed=gates.passed_gates(locks),
                        allow_gate_override=args.dry_run_without_gates)
    state = campaign.run()
    _print(_summary(state, run_dir))
    return 0 if state["verdict"]["target_met"] else 1


def _command() -> str:
    """How this program was started, for instructions that tell a session what to run next."""
    program = Path(sys.argv[0])
    return str(program) if program.name == "pvagent" else f"{sys.executable} -m pvagent.cli"


def _pages(text: str, size: int) -> list[str]:
    """Split text into pages of at most `size` characters, at line ends wherever a line fits on a page."""
    if size <= 0 or len(text) <= size:
        return [text]
    pages, current = [], ""
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            if current:
                pages.append(current)
                current = ""
            pages.append(line[:size])
            line = line[size:]
        if len(current) + len(line) > size:
            pages.append(current)
            current = ""
        current += line
    return pages + ([current] if current else [])


def _show(run_dir: Path, doc: str, page: int = 1, text: str | None = None) -> int:
    """Print one page of a session document.

    Agent hosts shorten or summarise long tool output, which would change what the model reads; a session
    opened with --page-chars gets every output verbatim in pages below that size.
    """
    folder = run_dir / "session"
    if text is not None:
        folder.mkdir(exist_ok=True)
        (folder / f"{doc}.md").write_text(text, encoding="utf-8")
    elif not (folder / f"{doc}.md").exists():
        raise SystemExit(f"no session output named {doc} in {run_dir}")
    size = json.loads((folder / "settings.json").read_text())["page_chars"] if (folder / "settings.json").exists() else 0
    pages = _pages((folder / f"{doc}.md").read_text(encoding="utf-8"), size)
    if not 1 <= page <= len(pages):
        raise SystemExit(f"{doc} has pages 1 to {len(pages)}")
    if len(pages) == 1:
        print(pages[0].rstrip("\n"))
        return 0
    rest = (f"This output continues. Read every page before acting. Next: {_command()} page --run {run_dir} --doc {doc} --page {page + 1}"
            if page < len(pages) else "End of this output.")
    print(f"{pages[page - 1]}\n[page {page} of {len(pages)}. {rest}]")
    return 0


def cmd_page(args) -> int:
    return _show(Path(args.run), args.doc, args.page)


def cmd_session(args) -> int:
    """Open a run for a tool-calling agent session and print everything a language model is given."""
    from . import gates
    from .agent.campaign import Campaign, new_run_dir
    from .agent.objectives import make_objective
    from .agent.policy import ScriptedPolicy, session_briefing
    from .locks import load_locks

    locks = load_locks()
    run_dir = Path(args.run_dir) if args.run_dir else new_run_dir(f"{args.objective}-agent")
    if (run_dir / "ledger.jsonl").exists():
        raise SystemExit(f"{run_dir} already holds a run; choose a new directory")
    (run_dir / "session").mkdir(parents=True, exist_ok=True)
    (run_dir / "session" / "settings.json").write_text(json.dumps({"page_chars": args.page_chars}) + "\n")
    label = f"agent:{args.driver}"
    campaign = Campaign(make_objective(args.objective, locks), ScriptedPolicy([], label=label), run_dir, locks=locks,
                        gates_passed=gates.passed_gates(locks))
    campaign.open()
    return _show(run_dir, "briefing", text=session_briefing(_command(), run_dir, label, campaign.objective.describe(locks), campaign.brief()))


def _one_step(run_dir: Path, action: dict, objective_name: str | None, dry_run: bool = False) -> tuple:
    from . import gates
    from .agent.campaign import Campaign, closed_reason
    from .agent.objectives import make_objective
    from .agent.policy import ScriptedPolicy
    from .agent.report import write_report
    from .ledger import Ledger
    from .locks import load_locks

    locks = load_locks()
    policy = ScriptedPolicy([action], label="operator")
    if (run_dir / "ledger.jsonl").exists():
        ended = closed_reason(Ledger(run_dir / "ledger.jsonl").read(), action)
        if ended:
            raise SystemExit(f"no action taken: {ended}")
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
    return campaign, state


def _agent_step_text(campaign, state: dict) -> str:
    """What an agent session reads after a step: the next state brief, or the end of the run."""
    from .agent.brief import build_brief
    from .benchmark import Verdict

    verdict, last = Verdict(**state["verdict"]), state["history"][-1]["result_text"]
    if state["stop_reason"] == "paused":
        return build_brief(campaign.objective, campaign.locks, campaign.ctx.records, verdict, state["step"], campaign.gates_passed, last)
    return "\n".join([
        "## Result of your last action", last, "",
        "## RUN ENDED", f"Stop reason: {state['stop_reason']} after step {state['step']}.",
        f"Benchmark verdict (computed, not judged): {verdict.status}: {verdict.reason}",
        f"Report: {campaign.run_dir / 'report.md'}", "Take no further action.",
    ])


def cmd_step(args) -> int:
    from .ledger import Ledger

    run_dir = Path(args.run)
    if (args.args is None) == (args.args_file is None):
        raise SystemExit("give the tool arguments with exactly one of --args and --args-file")
    try:
        tool_args = json.loads(args.args if args.args is not None else Path(args.args_file).read_text())
    except json.JSONDecodeError as exc:
        raise SystemExit(f"no action taken: the tool arguments are not valid JSON ({exc})")
    if not isinstance(tool_args, dict):
        raise SystemExit("no action taken: the tool arguments must be a JSON object")
    campaign, state = _one_step(run_dir, {"tool": args.tool, "args": tool_args}, args.objective, args.dry_run_without_gates)
    if str(Ledger(run_dir / "ledger.jsonl").read()[0]["payload"]["policy"]).startswith("agent:"):
        return _show(run_dir, f"step-{state['step']:04d}", text=_agent_step_text(campaign, state))
    last = state["history"][-1]
    _print({"step": last["step"], "tool": last["tool"], "ok": last["ok"], "result": json.loads(last["result_text"]) if last["result_text"].endswith("}") else last["result_text"],
            "benchmark": {"status": state["verdict"]["status"], "reason": state["verdict"]["reason"], "next_required": state["verdict"].get("next_required")},
            "stop_reason": state["stop_reason"]})
    return 0


def cmd_scaps_ingest(args) -> int:
    action = {"tool": "scaps_cross_validation", "args": {
        "rationale": "Ingest SCAPS-1D results supplied by the operator.", "action": "ingest", "record_id": args.record,
        "top_iv_file": args.top, "bottom_iv_file": args.bottom}}
    _, state = _one_step(Path(args.run), action, None)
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

    session = sub.add_parser("session", help="open a run that a tool-calling agent session drives with `step`")
    session.add_argument("--objective", required=True, choices=["lookup", "reproduction", "screening"])
    session.add_argument("--driver", required=True, help="the model making the decisions, recorded in the ledger as agent:<driver>")
    session.add_argument("--run-dir")
    session.add_argument("--page-chars", type=int, default=0,
                         help="print every output in pages of at most this many characters (0: no paging); "
                              "use it when the agent host shortens long tool output")
    session.set_defaults(func=cmd_session)

    page = sub.add_parser("page", help="print a further page of an agent session output")
    page.add_argument("--run", required=True)
    page.add_argument("--doc", required=True, help="briefing, or step-0001 and so on")
    page.add_argument("--page", type=int, required=True)
    page.set_defaults(func=cmd_page)

    step = sub.add_parser("step", help="take one action chosen by an operator or an agent session")
    step.add_argument("--run", required=True, help="run directory (created if new)")
    step.add_argument("--objective", choices=["lookup", "reproduction", "screening"], help="needed for a new run")
    step.add_argument("--tool", required=True)
    step.add_argument("--args", help="JSON object of tool arguments")
    step.add_argument("--args-file", help="file holding the JSON object of tool arguments")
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

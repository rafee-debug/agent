"""The loop: policies, LangGraph wiring, stopping rules, audit, replay, report and gates."""

from __future__ import annotations

import json
import re

import pytest

from conftest import FUTSCHER_DOI, FakeHttp, synthetic_subcell_curves, write_synthetic_scaps_iv
from pvagent import CLAIM_LABEL
from pvagent.agent.audit import audit_run, replay_simulations
from pvagent.agent.brief import build_brief
from pvagent.agent.campaign import Campaign, load_records
from pvagent.agent.objectives import make_objective
from pvagent.agent.policy import LLMPolicy, ScriptedPolicy, load_system_prompt
from pvagent.ledger import Ledger
from pvagent.physics import detailed_balance as db
from pvagent.tools.registry import TOOL_NAMES


def _campaign(locks, tmp_path, objective, steps, name="run", gates=("G3",), max_steps=None, policy=None):
    obj = make_objective(objective, locks, max_steps=max_steps)
    return Campaign(obj, policy or ScriptedPolicy(steps), tmp_path / name, locks=locks, http=FakeHttp(), gates_passed=set(gates))


def lit(query="perovskite silicon tandem current matching", **extra):
    return {"tool": "search_literature", "args": {"rationale": "what is known", "query": query, **extra}}


def dbq(formula="CsPbI3", **extra):
    return {"tool": "query_materials_database", "args": {"rationale": "is it known", "formula": formula, **extra}}


def cand(gap=1.68, thickness=550.0, arc=100.0, absorber="Cs0.25FA0.75Pb(I0.8Br0.2)3"):
    return lambda records: {"tool": "run_simulation", "args": {
        "rationale": "candidate", "mode": "candidate", "absorber": absorber, "top_bandgap_eV": gap, "top_thickness_nm": thickness,
        "arc_thickness_nm": arc, "evidence_ids": [e.evidence_id for e in records.evidence]}}


def prepare():
    return lambda records: {"tool": "scaps_cross_validation", "args": {
        "rationale": "independent check", "action": "prepare", "record_id": records.simulations[-1].record_id}}


def reference(case_id):
    return {"tool": "run_simulation", "args": {"rationale": "reproduce", "mode": "reference_case", "reference_case_id": case_id}}


# ----------------------------------------------------------------- scripted loops

def test_lookup_loop_stops_only_when_the_benchmark_is_met(locks, tmp_path):
    state = _campaign(locks, tmp_path, "lookup", [lit(), lit(doi=FUTSCHER_DOI), dbq(database="aflow")]).run()
    assert (state["verdict"]["status"], state["stop_reason"], state["step"]) == ("MET", "benchmark", 3)
    wrong = _campaign(locks, tmp_path, "lookup", [dbq("CsPbBr3")], name="wrong").run()
    assert wrong["verdict"]["status"] == "NOT_MET" and wrong["stop_reason"] == "halted_by_agent"


def test_reproduction_loop_audit_and_replay(locks, tmp_path):
    steps = [lit(doi=FUTSCHER_DOI)] + [reference(c["id"]) for c in locks.cases["cases"]]
    campaign = _campaign(locks, tmp_path, "reproduction", steps)
    state = campaign.run()
    assert (state["verdict"]["status"], state["stop_reason"], state["step"]) == ("MET", "benchmark", 13)
    audit = audit_run(campaign.run_dir)
    assert audit["passed"], [c for c in audit["checks"] if not c["passed"]]
    replay = replay_simulations(campaign.run_dir, tmp_path / "scratch")
    assert replay["simulations"] == 12 and replay["all_identical"]
    report = (campaign.run_dir / "report.md").read_text()
    assert CLAIM_LABEL in report and "Benchmark met" in report


def test_screening_loop_iterates_until_target_then_waits_for_scaps(locks, tmp_path):
    steps = [lit(), dbq("MAPbI3"), cand(1.57, 500.0, 100.0, "MAPbI3"), dbq("CsPbI3"), cand(), prepare(), lit("should never run")]
    campaign = _campaign(locks, tmp_path, "screening", steps)
    state = campaign.run()
    assert (state["verdict"]["status"], state["stop_reason"], state["step"]) == ("MET_SOLCORE_ONLY", "benchmark", 6)
    sims = campaign.ctx.records.simulations
    assert sims[0].metrics.pce_percent < 30.0 <= sims[1].metrics.pce_percent  # first candidate failed, loop went on
    assert audit_run(campaign.run_dir)["passed"]
    report = (campaign.run_dir / "report.md").read_text()
    assert "Target met in Solcore only. Cross-validation pending" in report
    assert "SCAPS-1D has not been run; there is no cross-validation result" in report
    assert json.loads((campaign.run_dir / "report.json").read_text())["claim_label"] == CLAIM_LABEL


def test_resume_and_ingest_synthetic_scaps_results(locks, tmp_path):
    pytest.importorskip("pyscaps")
    campaign = _campaign(locks, tmp_path, "screening", [lit(), dbq(), cand(), prepare()])
    campaign.run()
    record = campaign.ctx.records.simulations[-1]
    package = campaign.run_dir / "scaps" / record.record_id
    for name, (voltage, current) in zip(("top", "bottom"), synthetic_subcell_curves(record)):
        write_synthetic_scaps_iv(package / "results" / f"{record.record_id}_{name}.iv", voltage, current)
    ingest = {"tool": "scaps_cross_validation", "args": {"rationale": "ingest", "action": "ingest", "record_id": record.record_id}}
    resumed = Campaign.resume(campaign.run_dir, ScriptedPolicy([ingest], "operator"), locks=locks, http=FakeHttp())
    assert len(resumed.ctx.records.simulations) == 1 and resumed._initial["step"] == 4
    state = resumed.run(max_new_steps=1)
    assert (state["verdict"]["status"], state["stop_reason"], state["step"]) == ("CROSS_VALIDATED", "benchmark", 5)
    assert audit_run(campaign.run_dir)["passed"]
    assert "cross-validated" in (campaign.run_dir / "report.md").read_text()


def test_budgets_halts_and_invalid_actions_end_the_loop_as_not_met(locks, tmp_path):
    weak = cand(1.57, 500.0, 100.0, "MAPbI3")
    out = _campaign(locks, tmp_path, "screening", [lit(), dbq("MAPbI3")] + [lit(f"q{i}") for i in range(10)], name="steps", max_steps=5).run()
    assert (out["verdict"]["status"], out["stop_reason"], out["step"]) == ("NOT_MET", "step_budget_exhausted", 5)
    halt = {"tool": "halt_investigation", "args": {"rationale": "The photon budget cannot supply the current.", "category": "target_unreachable"}}
    out = _campaign(locks, tmp_path, "screening", [lit(), dbq("MAPbI3"), weak, halt], name="halt").run()
    assert (out["verdict"]["status"], out["stop_reason"]) == ("NOT_MET", "halted_by_agent")
    assert "Target NOT met" in (tmp_path / "halt" / "report.md").read_text()
    bad = [{"tool": "declare_victory", "args": {}}, {"tool": "run_simulation", "args": {"mode": "candidate"}}]
    campaign = _campaign(locks, tmp_path, "screening", bad + [lit()], name="bad", max_steps=3)
    out = campaign.run()
    assert out["verdict"]["status"] == "NOT_MET" and [h["ok"] for h in out["history"]] == [False, False, True]
    assert campaign.ctx.records.simulations == []


def test_candidate_simulation_budget(locks, tmp_path):
    obj = make_objective("screening", locks)
    assert (obj.max_steps, obj.max_candidate_simulations) == (40, 20)
    campaign = Campaign(obj.__class__(obj.name, obj.title, obj.case_ids, 40, 2), ScriptedPolicy(
        [lit(), dbq("MAPbI3"), cand(1.57, 500.0, 100.0, "MAPbI3"), cand(1.57, 450.0, 100.0, "MAPbI3"), cand()]),
        tmp_path / "simbudget", locks=locks, http=FakeHttp(), gates_passed={"G3"})
    out = campaign.run()
    assert (out["verdict"]["status"], out["stop_reason"], out["step"]) == ("NOT_MET", "simulation_budget_exhausted", 4)


def test_gate_override_runs_never_count(locks, tmp_path):
    campaign = Campaign(make_objective("screening", locks), ScriptedPolicy([lit(), dbq(), cand(), prepare()]), tmp_path / "dry",
                        locks=locks, http=FakeHttp(), gates_passed=set(), allow_gate_override=True)
    out = campaign.run()
    assert out["verdict"]["status"] == "NOT_MET"
    assert campaign.ctx.records.simulations[0].metrics.pce_percent >= 30.0
    assert any("GATE OVERRIDE" in w for w in campaign.ctx.records.simulations[0].warnings)
    assert "GATE OVERRIDE" in (tmp_path / "dry" / "report.md").read_text()


def test_audit_flags_simulation_before_lookup_and_ledger_edits(locks, tmp_path):
    campaign = _campaign(locks, tmp_path, "reproduction", [reference(c["id"]) for c in locks.cases["cases"]])
    assert campaign.run()["verdict"]["status"] == "MET"
    checks = {c["check"]: c["passed"] for c in audit_run(campaign.run_dir)["checks"]}
    assert checks["lookup_before_first_simulation"] is False and checks["ledger_chain_intact"] is True
    path = campaign.run_dir / "ledger.jsonl"
    path.write_text(path.read_text().replace('"pce_percent":45.1', '"pce_percent":46.1', 1))
    assert {c["check"]: c["passed"] for c in audit_run(campaign.run_dir)["checks"]}["ledger_chain_intact"] is False


# ------------------------------------------------------------- model-driven policy

class FakeToolCallingModel:
    """Stands in for a chat model: replays scripted tool calls and records what it was shown."""

    model = "fake-model"

    def __init__(self, replies):
        self.replies, self.seen, self.bound = list(replies), [], None

    def bind_tools(self, tools, **kwargs):
        self.bound = (tools, kwargs)
        return self

    def invoke(self, messages):
        from langchain_core.messages import AIMessage

        self.seen.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        calls = [{"name": name, "args": args, "id": f"x{i}"} for i, (name, args) in enumerate(reply)]
        return AIMessage(content="thinking aloud" if not calls else "", tool_calls=calls)


def test_llm_policy_executes_one_action_per_turn_and_survives_bad_turns(locks, tmp_path):
    model = FakeToolCallingModel([
        [],  # no tool call at all
        RuntimeError("provider down"),
        [("search_literature", {"rationale": "start with what is published", "query": "x", "doi": FUTSCHER_DOI}),
         ("run_simulation", {"rationale": "second call must be ignored", "mode": "reference_case", "reference_case_id": "futscher2016_2T_1.73eV"})],
        [("run_simulation", {"rationale": "reproduce", "mode": "reference_case", "reference_case_id": "futscher2016_2T_1.73eV"})],
    ])
    policy = LLMPolicy(model)
    assert policy.label == "llm:fake-model" and model.bound[1] == {"tool_choice": "any", "parallel_tool_calls": False}
    assert [t["function"]["name"] for t in model.bound[0]] == list(TOOL_NAMES)
    obj = make_objective("reproduction", locks, case_ids=["futscher2016_2T_1.73eV"])
    campaign = Campaign(obj, policy, tmp_path / "llm", locks=locks, http=FakeHttp())
    state = campaign.run()
    assert (state["verdict"]["status"], state["stop_reason"], state["step"]) == ("MET", "benchmark", 4)
    assert [h["tool"] for h in state["history"]] == ["__none__", "__none__", "search_literature", "run_simulation"]
    assert len(campaign.ctx.records.simulations) == 1  # the second call of turn 3 was not executed
    decisions = [e["payload"] for e in Ledger(campaign.run_dir / "ledger.jsonl").read() if e["kind"] == "decision"]
    assert decisions[2]["tool_calls_emitted"] == 2 and "no tool call" in decisions[0]["invalid"]
    # what the model was shown: system prompt, objective, then the state brief with the real results so far
    first, last = model.seen[0], model.seen[-1]
    assert first[0].content == load_system_prompt() and "futscher2016_2T_1.73eV" in first[1].content
    assert last[-1].content.startswith("## State after step 3") and "NOT_MET" in last[-1].content
    assert last[-2].type == "tool" and FUTSCHER_DOI in last[-2].content
    audit = {c["check"]: c for c in audit_run(campaign.run_dir)["checks"]}
    assert audit["lookup_before_first_simulation"]["passed"] and "only the first was executed" in audit["single_tool_call_per_turn"]["detail"]


def test_three_invalid_turns_stop_the_loop(locks, tmp_path):
    policy = LLMPolicy(FakeToolCallingModel([[], [], [], []]))
    state = Campaign(make_objective("lookup", locks), policy, tmp_path / "stuck", locks=locks, http=FakeHttp()).run()
    assert (state["verdict"]["status"], state["stop_reason"], state["step"]) == ("NOT_MET", "no_valid_action", 3)


def test_brief_is_built_from_records_only(locks, tmp_path):
    campaign = _campaign(locks, tmp_path, "screening", [lit(), dbq(), cand(1.57, 500.0, 100.0, "MAPbI3")], max_steps=3)
    state = campaign.run()
    start, records, _ = load_records(campaign.run_dir)
    verdict = campaign.objective.evaluate(locks, records, {"G3"})
    brief = build_brief(campaign.objective, locks, records, verdict, state["step"], {"G3"})
    assert "NOT_MET" in brief and "ev-0001 literature" in brief and "| sim-0001 | candidate | Eg 1.57 eV, 500 nm, ARC 100 nm |" in brief
    assert start["policy"] == "scripted" and start["target_sha256"] == locks.target_sha256


# ------------------------------------------------------------------ system prompt

def test_system_prompt_covers_the_research_protocol():
    prompt = load_system_prompt()
    for heading in ("# Rules of evidence", "# Where to start", "# Device physics you are expected to use",
                    "# Reading a result before acting on it", "# Choosing the next action", "# When to halt"):
        assert heading in prompt
    assert "It alone can end the investigation with success" in prompt and "Do not simulate first" in prompt
    assert "never an experimental result or a discovery" in prompt


def test_reference_table_in_the_prompt_matches_the_physics():
    """The anchors the model is told to trust must be the numbers the physics module computes."""
    rows = re.findall(r"^\| (1\.\d\d) \| ([\d.]+) \| ([\d.]+) \| ([\d.]+) \|$", load_system_prompt(), flags=re.M)
    assert len(rows) == 6
    for gap, jsc, voc, pce in rows:
        limit = db.sq_limit(float(gap), 298.15, 1.0)
        assert 0.1 * limit["jsc"] == pytest.approx(float(jsc), abs=0.06)
        assert limit["voc"] == pytest.approx(float(voc), abs=0.0006)
        assert limit["pce_percent"] == pytest.approx(float(pce), abs=0.06)
    assert db.sq_limit(1.34, 298.15, 2.0)["pce_percent"] == pytest.approx(33.16, abs=0.02)

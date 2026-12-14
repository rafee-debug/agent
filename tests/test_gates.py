"""Regression checks for scientific failure modes, independent of network or model."""
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from pvagent.agent import candidates, diagnostic_candidates, reproduction_failure, run
from pvagent.critic import result_summary
from pvagent.diagnostics import CHECKS, diagnose
from pvagent.journal import Journal
from pvagent.physics import LOCK, ROOT, operating_points

P = json.loads(LOCK.read_bytes())
BASE = P["reference_rs_ohm_cm2"]


def sim(tool, rs, metrics, **kw):
    return {"tool": tool, "args": {"rs": rs, **kw}, "output": {"metrics": metrics}}


def samples():
    return [sim(k, BASE, P["published"]) for k in ("solcore", "helioloop_device")]


class TestScientificGates(unittest.TestCase):
    def test_missing_baseline_is_pending_and_blocks_screening(self):
        material = {"tool": "materials", "args": {"formula": P["hill_formula"]}, "output": {}}
        rows = [material, samples()[0]]
        verdict = result_summary(rows, P)
        missing = verdict["reproduction"]["helioloop_device"]
        self.assertEqual(missing, {"status": "missing", "passed": False,
                                   "failed_metrics": {}, "absolute_errors": {}})
        self.assertFalse(verdict["reference_validated"])
        self.assertIsNone(reproduction_failure(verdict["reproduction"]))
        simulations = [a for a in candidates(rows, P) if a["tool"] in ("solcore", "helioloop_device")]
        self.assertEqual(simulations, [{"tool": "helioloop_device", "args": {"rs": BASE}}])

    def test_solcore_only_miss_diagnosed_once_without_planner_or_retry(self):
        ref = P["published"]["voc_V"]
        row = sim("solcore", BASE, dict(P["published"], voc_V=ref - 0.030))
        row["output"]["curve"] = "baseline.csv"
        with tempfile.TemporaryDirectory() as tmp:
            journal = Journal(tmp)
            try:
                journal.log("tool_result", row)
                planner = Mock()
                with patch("pvagent.agent.run_tool") as solver:
                    for _ in range(2):
                        report = run(journal, P, planner)
                        self.assertEqual(report["status"], "REPRODUCTION_FAILED")
                        self.assertIn("helioloop_device: no completed baseline run", report["message"])
                        self.assertIn("solcore voc_V", report["message"])
                        self.assertIn("Human review", report["message"])
                    solver.assert_not_called()
                planner.pick.assert_not_called()
                journal.verify()
            finally:
                journal.db.close()
        self.assertEqual(candidates([row], P), [])
        self.assertEqual([d["check"] for d in report["diagnostics"]], list(CHECKS))
        check = report["reproduction"]["solcore"]
        self.assertEqual(check["status"], "missed")
        self.assertEqual(set(check["failed_metrics"]), {"voc_V"})
        miss = check["failed_metrics"]["voc_V"]
        self.assertAlmostEqual(miss["observed"], ref - 0.030)
        self.assertEqual(miss["reference"], ref)
        self.assertAlmostEqual(miss["absolute_error"], 0.030)
        self.assertAlmostEqual(miss["excess_over_tolerance"], 0.015)
        self.assertAlmostEqual(miss["relative_error_pct"], 100 * 0.030 / ref)
        self.assertAlmostEqual(miss["excess_over_tolerance_pct"], 100)

    def test_multiple_misses_are_attributed_to_the_right_engine(self):
        ref = P["published"]
        rows = [sim("helioloop_device", BASE, dict(ref, jsc_mA_cm2=ref["jsc_mA_cm2"]-1, ff_pct=ref["ff_pct"]+2)),
                sim("solcore", BASE, dict(ref, pce_pct=ref["pce_pct"]-0.75))]
        verdict = result_summary(rows, P)
        failed = verdict["reproduction"]
        self.assertEqual(set(failed["helioloop_device"]["failed_metrics"]), {"jsc_mA_cm2", "ff_pct"})
        self.assertEqual(set(failed["solcore"]["failed_metrics"]), {"pce_pct"})
        for engine, metric, excess in [("helioloop_device", "jsc_mA_cm2", 0.45), ("helioloop_device", "ff_pct", 0.5),
                                       ("solcore", "pce_pct", 0.5)]:
            self.assertAlmostEqual(failed[engine]["failed_metrics"][metric]["excess_over_tolerance"], excess)
            self.assertIn(f"{engine} {metric}", reproduction_failure(failed))
        self.assertFalse(verdict["reference_validated"])
        self.assertEqual(candidates(rows, P), [])

    def test_passing_baselines_have_no_diagnosis(self):
        rows = samples()
        rows[0]["output"]["metrics"] = dict(P["published"], ff_pct=P["published"]["ff_pct"]+1)
        verdict = result_summary(rows, P)
        self.assertTrue(verdict["reference_validated"])
        for check in verdict["reproduction"].values():
            self.assertEqual(check["status"], "passed")
            self.assertEqual(check["failed_metrics"], {})
        self.assertIsNone(reproduction_failure(verdict["reproduction"]))

    def test_materials_and_both_baselines_required(self):
        self.assertTrue(all(a["tool"] not in {"solcore","helioloop_device"} for a in candidates([], P)))
        for missing in ([], samples()[:1], samples()[1:]):
            self.assertTrue(all(a["args"].get("rs", BASE) == BASE for a in candidates(missing, P)))

    def test_same_design_and_both_engines_required(self):
        m = dict(P["published"], pce_pct=10.0)
        sol = sim("solcore", 1.54, m)
        for other in ([], [sim("helioloop_device", 1.55, m)], [sim("helioloop_device", 1.54, dict(m, pce_pct=9.999999))],
                      [sim("helioloop_device", 1.54, dict(m, voc_V=m["voc_V"]+0.020))]):
            self.assertEqual(result_summary(samples()+[sol]+other, P)["accepted_designs"], [])
        self.assertEqual(result_summary(samples()+[sol,sim("helioloop_device",1.54,m)], P)["accepted_designs"], [1.54])

    def test_nan_and_bad_reference_fail(self):
        m = dict(P["published"], pce_pct=10.1)
        bad = [sim("helioloop_device", BASE, dict(P["published"], ff_pct=math.nan)), samples()[0]]
        self.assertFalse(result_summary(bad, P)["reference_validated"])
        self.assertEqual(result_summary(bad+[sim(k,1.5,m) for k in ("solcore","helioloop_device")], P)["accepted_designs"], [])

    def test_catalog_with_distinct_composition(self):
        reference = {"composition":"known", "hill_formula":"CsI3Pb", "rs_ohm_cm2":BASE}
        proposed = {"composition":"variant", "hill_formula":"CsI3Sn", "rs_ohm_cm2":BASE}
        p = {**P,"catalog":{"known":reference,"variant":proposed},"reference_id":"known"}
        seen = [{"tool":"materials","args":{"formula":"CsI3Pb"},"output":{"total":0}}]
        def candidate_calls(rows):
            return [a for a in candidates(rows,p) if a["args"].get("case")=="variant"]
        self.assertFalse(candidate_calls(seen))
        seen += [sim(k,BASE,P["published"],case="known") for k in ("helioloop_device","solcore")]
        self.assertFalse(candidate_calls(seen))
        self.assertIn({"tool":"materials","args":{"formula":"CsI3Sn"}},candidates(seen,p))
        seen.append({"tool":"materials","args":{"formula":"CsI3Sn"},"output":{"total":0}})
        self.assertEqual(candidate_calls(seen),[{"tool":"solcore","args":{"case":"variant","rs":BASE}}])

    def test_raw_units_and_missing_voc(self):
        v = np.linspace(0,1.0,101)
        m = operating_points(v,40*(1-v))
        self.assertAlmostEqual(m["pce_pct"],10.)
        self.assertAlmostEqual(m["ff_pct"],25.)
        with self.assertRaises(ValueError):
            operating_points(v,40*(1-v)+1)

    def test_changed_evidence_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            j = Journal(tmp)
            raw = j.root/"curve.csv"
            try:
                raw.write_text("first", encoding="utf-8")
                j.log("test",{"files":j.hashes([raw])})
                j.verify()
                raw.write_text("second",encoding="utf-8")
                with self.assertRaises(ValueError):
                    j.verify()
            finally:
                j.db.close()


class TestBaselineDiagnostics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.journal = Journal(temp.name)
        self.addCleanup(self.journal.db.close)
        self.planner = Mock(model="picker")
        self.planner.pick.return_value = "A1"
        self.journal.log("tool_result", {"tool": "materials", "args": {"formula": P["hill_formula"]},
                                         "output": {"total": 0, "entries": []}})

    def result(self, engine, *, miss=False, rs=BASE):
        metrics = dict(P["published"], jmpp_mA_cm2=18.)
        if miss:
            metrics["voc_V"] += .3
        row = sim(engine, rs, metrics)
        row["output"]["curve"] = "baseline.csv"
        row["call"] = 42
        self.journal.log("tool_result", row)
        return row

    def events(self, kind):
        return [row for _, _, k, row, *_ in self.journal.events() if k == kind]

    def test_miss_diagnosed_in_selected_order_once_then_human_review(self):
        self.result("solcore")
        self.planner.pick.side_effect = lambda _, choices, messages: next(reversed(choices))
        with patch("pvagent.agent.run_tool", side_effect=lambda *_: self.result("helioloop_device", miss=True)) as solver:
            for _ in range(2):
                report = run(self.journal, P, self.planner)
                self.assertEqual(report["status"], "REPRODUCTION_FAILED")
                self.assertTrue(report["human_review_required"])
                self.assertIn("helioloop_device voc_V", report["message"])
                self.assertIn("Human review", report["message"])
                self.assertFalse(report["reference_validated"])
            solver.assert_called_once()
        checks = self.events("diagnostic")
        selected_checks = list(reversed(CHECKS))
        self.assertEqual([r["check"] for r in checks], selected_checks)
        self.assertEqual(report["diagnostics"], checks)
        self.assertEqual(diagnostic_candidates(checks), [])
        self.assertEqual(self.planner.pick.call_count, 5)
        for i, (event, invocation) in enumerate(zip(checks, self.planner.pick.call_args_list[1:])):
            self.assertIs(type(event["passed"]), bool)
            self.assertTrue(event["observations"])
            self.assertFalse(event["restart_baseline"])
            _, choices, messages = invocation.args
            self.assertEqual([a["args"]["check"] for a in choices.values()], list(CHECKS)[:4-i])
            self.assertTrue(all(a["tool"] == "diagnose" for a in choices.values()))
            context = json.loads(messages[1]["content"])
            self.assertEqual(context["admissible_calls"], choices)
            self.assertEqual([d["check"] for d in context["prior_checks"]], selected_checks[:i])
        self.assertEqual([d["agent"] for d in self.events("decision")], ["simulation"] + ["debugging"] * 4)
        self.assertEqual(len(self.events("critic")), 2)
        self.journal.verify()

    def test_committed_simulation_is_judged_on_resume_without_running_again(self):
        def pick(journal, options, messages):
            next_action = options["A1"]
            if next_action["args"].get("rs") != BASE:
                raise ValueError("Stop before screening")
            return "A1"

        self.planner.pick.side_effect = pick
        original_log = self.journal.log

        def interrupt(kind, row):
            if kind == "critic":
                raise RuntimeError("Interrupted before the verdict was committed")
            return original_log(kind, row)

        def simulate(journal, action, protocol):
            return self.result(action["tool"])

        with patch("pvagent.agent.run_tool", side_effect=simulate) as solver:
            with patch.object(self.journal, "log", side_effect=interrupt):
                with self.assertRaisesRegex(RuntimeError, "Interrupted before the verdict"):
                    run(self.journal, P, self.planner)
            self.assertEqual(solver.call_count, 1)
            report = run(self.journal, P, self.planner)
            self.assertEqual([c.args[1]["tool"] for c in solver.call_args_list], ["solcore", "helioloop_device"])
        self.assertEqual([c["reference_validated"] for c in self.events("critic")], [False, True])
        self.assertEqual(report["status"], "BLOCKED")

    def test_missing_passed_and_candidate_miss_never_start_diagnostics(self):
        self.planner.pick.side_effect = ValueError("stop here")
        with patch("pvagent.lab.diagnose") as probe:
            self.result("solcore")
            run(self.journal, P, self.planner)
            self.result("helioloop_device")
            run(self.journal, P, self.planner)
            self.result("solcore", rs=1.2, miss=True)
            run(self.journal, P, self.planner)
            probe.assert_not_called()
        self.assertFalse(self.events("diagnostic"))

    def test_interrupted_checklist_resumes_even_if_picker_is_invalid(self):
        self.result("solcore")
        self.result("helioloop_device", miss=True)
        first = diagnose("deck_parameters", self.journal.root, P, self.events("tool_result"))
        self.journal.log("diagnostic", first)
        self.planner.pick.return_value = "screen anyway"
        with patch("pvagent.agent.run_tool") as solver:
            report = run(self.journal, P, self.planner)
            solver.assert_not_called()
        self.assertEqual(report["status"], "REPRODUCTION_FAILED")
        self.assertEqual([r["check"] for r in self.events("diagnostic")], list(CHECKS))
        self.assertEqual(self.planner.pick.call_count, 3)

    def test_real_correction_discards_both_old_baselines_and_gates_screening(self):
        archive = Journal(ROOT/"evidence/device-baseline-20261210")
        self.addCleanup(archive.db.close)
        archive.verify()
        rows = [r for _, _, k, r, *_ in archive.events() if k == "tool_result"
                and r["tool"] in ("solcore", "helioloop_device")]
        for row in rows:
            for filename in row["files"]:
                path = self.journal.root/filename
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(archive.root/filename, path)
            self.journal.log("tool_result", row)
        calls = []

        def simulate(journal, action, protocol):
            calls.append((action["tool"], action["args"]["rs"]))
            return self.result(action["tool"])

        screens = []
        def pick(journal, choices, messages):
            if choices["A1"]["tool"] == "diagnose":
                return "A1"
            screens.extend(choices.values())
            raise ValueError("stop at screening")

        self.planner.pick.side_effect = pick
        with patch("pvagent.agent.run_tool", side_effect=simulate):
            report = run(self.journal, P, self.planner)
        self.assertEqual(calls, [("solcore", BASE), ("helioloop_device", BASE)])
        self.assertEqual([r["reference_validated"] for r in self.events("critic")], [False, False, True])
        self.assertTrue(any(a["tool"] == "solcore" and a["args"]["rs"] < BASE for a in screens))
        self.assertTrue(report["reference_validated"])
        self.assertEqual(len(report["measurements"]), 2)
        self.assertEqual([d["passed"] for d in report["diagnostics"]], [True, True, False])
        sheet = report["diagnostics"][-1]
        self.assertTrue(sheet["restart_baseline"])
        self.assertTrue(sheet["observations"][-2]["harmonic_understates"])
        self.assertEqual(self.planner.pick.call_count, 4)
        self.journal.verify()

    def test_failed_recheck_continues_remaining_checks_and_never_screens(self):
        self.result("solcore")
        self.result("helioloop_device", miss=True)
        def probe(check, *_):
            return {"check": check, "passed": False, "observations": [],
                    "restart_baseline": check == "units_and_exponents"}
        def simulate(journal, action, protocol):
            return self.result(action["tool"], miss=action["tool"] == "helioloop_device")
        with patch("pvagent.lab.diagnose", side_effect=probe), \
                patch("pvagent.agent.run_tool", side_effect=simulate) as solver:
            report = run(self.journal, P, self.planner)
            run(self.journal, P, self.planner)
        self.assertEqual(solver.call_count, 2)
        self.assertEqual([d["check"] for d in self.events("diagnostic")], list(CHECKS))
        self.assertFalse(report["reference_validated"])
        self.assertEqual(report["status"], "REPRODUCTION_FAILED")
        self.assertTrue(all(not c["reference_validated"] for c in self.events("critic")))


if __name__ == "__main__":
    unittest.main()


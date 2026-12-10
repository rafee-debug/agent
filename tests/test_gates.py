"""Regression checks for scientific failure modes, independent of network or model."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from pvagent.agent import candidates, reproduction_failure, run
from pvagent.critic import result_summary
from pvagent.journal import Journal
from pvagent.physics import LOCK, operating_points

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

    def test_one_metric_miss_stops_on_resume_without_planner_or_retry(self):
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


if __name__ == "__main__":
    unittest.main()


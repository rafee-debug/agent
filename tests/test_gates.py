"""Regression checks for scientific failure modes, independent of network or model."""
import json
import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pvagent.agent import candidates
from pvagent.critic import result_summary
from pvagent.journal import Journal
from pvagent.physics import LOCK, operating_points

P = json.loads(LOCK.read_bytes())
BASE = P["reference_rs_ohm_cm2"]


def sim(tool, rs, metrics, **kw):
    return {"tool": tool, "args": {"rs": rs, **kw}, "output": {"metrics": metrics}}


def samples():
    return [sim(k, BASE, P["published"]) for k in ("solcore", "scaps")]


class TestScientificGates(unittest.TestCase):
    def test_materials_and_both_baselines_required(self):
        self.assertTrue(all(a["tool"] not in {"solcore","scaps"} for a in candidates([], P)))
        for missing in ([], samples()[:1], samples()[1:]):
            self.assertTrue(all(a["args"].get("rs", BASE) == BASE for a in candidates(missing, P)))

    def test_same_design_and_both_engines_required(self):
        m = dict(P["published"], pce_pct=10.0)
        sol = sim("solcore", 1.54, m)
        for other in ([], [sim("scaps", 1.55, m)], [sim("scaps", 1.54, dict(m, pce_pct=9.999999))],
                      [sim("scaps", 1.54, dict(m, voc_V=m["voc_V"]+0.020))]):
            self.assertEqual(result_summary(samples()+[sol]+other, P)["accepted_designs"], [])
        self.assertEqual(result_summary(samples()+[sol,sim("scaps",1.54,m)], P)["accepted_designs"], [1.54])

    def test_nan_and_bad_reference_fail(self):
        m = dict(P["published"], pce_pct=10.1)
        bad = [sim("scaps", BASE, dict(P["published"], ff_pct=math.nan)), samples()[0]]
        self.assertFalse(result_summary(bad, P)["reference_validated"])
        self.assertEqual(result_summary(bad+[sim(k,1.5,m) for k in ("solcore","scaps")], P)["accepted_designs"], [])

    def test_catalog_with_distinct_composition(self):
        reference = {"composition":"known", "hill_formula":"CsI3Pb", "rs_ohm_cm2":BASE}
        proposed = {"composition":"variant", "hill_formula":"CsI3Sn", "rs_ohm_cm2":BASE}
        p = {**P,"catalog":{"known":reference,"variant":proposed},"reference_id":"known"}
        seen = [{"tool":"materials","args":{"formula":"CsI3Pb"},"output":{"total":0}}]
        def candidate_calls(rows):
            return [a for a in candidates(rows,p) if a["args"].get("case")=="variant"]
        self.assertFalse(candidate_calls(seen))
        seen += [sim(k,BASE,P["published"],case="known") for k in ("scaps","solcore")]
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


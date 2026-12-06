import copy
import unittest

import numpy as np

from pvagent.agent import call
from pvagent.two_terminal.campaign import admissible, truth
from pvagent.two_terminal.electrical import critic, curve_rmse, series
from pvagent.two_terminal.reference import protocol, REF, numeric_pairs
from pvagent.physics import operating_points


class TandemPhysics(unittest.TestCase):
    def test_series_identical_linear_cells(self):
        v = np.linspace(-1, 1.2, 441)
        cell = np.c_[v, 20*(1-v)]
        curve = series(cell, cell)
        np.testing.assert_allclose(curve[:,1], 20-10*curve[:,0], atol=1e-12)
        self.assertAlmostEqual(operating_points(*curve.T)["pce_pct"], 10)

    def test_series_requires_bracket_and_monotone_branch(self):
        v = np.linspace(0.1,1.2,60)
        cell = np.c_[v, 20*(1-v)]
        with self.assertRaises(ValueError):
            series(cell,cell)
        cell[8,1] += 5
        with self.assertRaises(ValueError):
            series(cell,cell)

    def test_matching_is_independent_of_terminal_current(self):
        p = protocol()
        reference = truth(p)
        baseline = dict(reference, curve_rmse_V=0.)
        engines = {e:copy.deepcopy(baseline) for e in ("solcore","scaps")}
        self.assertTrue(critic(p, engines, reference)["passed"])
        for e in engines.values():
            e["top"]["jsc_mA_cm2"] += 0.52
        self.assertFalse(critic(p, engines, reference)["passed"])
        self.assertFalse(critic(p, engines, target=20)["passed"])

    def test_heldout_domain_and_nonfinite_data_fail(self):
        ref = numeric_pairs(REF/"JV_tandem_interpolated.txt")[::-1]
        self.assertIsNone(curve_rmse(ref, ref, [30]))
        p = protocol()
        engines = {e:dict(truth(p),curve_rmse_V=None) for e in ("solcore","scaps")}
        self.assertFalse(critic(p, engines, truth(p))["passed"])
        self.assertFalse(critic(p, {}, target=20)["passed"])

    def test_target_lock_is_only_available_after_reproduction(self):
        p = protocol()
        rows = []
        def record(tool, metrics=None, **args):
            rows.append({**call(tool,**args), "output":{"metrics": metrics or {}}})
        record("reference")
        record("method")
        for f in p["material_lookup"]:
            record("materials",formula=f)
        nm = p["top_absorber_nm"]
        allowed = admissible(p, rows)
        self.assertIn(call("optics",thickness_nm=nm), allowed)
        self.assertFalse(any(a["tool"]=="lock_target" for a in allowed))
        record("optics",thickness_nm=nm)
        ref = truth(p)
        for e in ("solcore","scaps"):
            for c in ("top","bottom"):
                record(e,ref[c],cell=c,thickness_nm=nm)
            record("series",ref["tandem"],engine=e,thickness_nm=nm)
            rows[-1]["output"]["curve_rmse_V"] = 0.
        self.assertNotIn(call("lock_target"),admissible(p,rows))
        p = dict(p, reference_inputs_fully_verified=True)
        allowed = admissible(p,rows)
        self.assertIn(call("lock_target"),allowed)
        self.assertFalse(any(a["args"].get("thickness_nm") in p["thickness_grid_nm"] for a in allowed))
        record("lock_target",{"target_pce_pct":32.8})
        self.assertIn(call("optics",thickness_nm=225),admissible(p,rows))
        rows[-2]["output"]["curve_rmse_V"] = .026
        self.assertFalse(any(a["args"].get("thickness_nm") in p["thickness_grid_nm"] for a in admissible(p,rows)))


import hashlib
import json
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import numpy as np

from pvagent.agent import candidates
from pvagent.critic import result_summary
from pvagent.diagnostics import CHECKS, diagnose
from pvagent.device_simulator.published import published_project
from pvagent.journal import Journal
from pvagent.studies import load_study
from pvagent.physics import DECK, LOCK


class DeviceCampaignTests(unittest.TestCase):
    def setUp(self):
        self.protocol = json.loads(LOCK.read_bytes())

    def test_prior_scaps_pair_cannot_validate_the_new_engine(self):
        p = self.protocol
        rows = [{"tool": engine, "args": {"rs": p["reference_rs_ohm_cm2"]},
                 "output": {"metrics": p["published"]}} for engine in ("solcore", "scaps")]
        verdict = result_summary(rows, p)
        self.assertFalse(verdict["reference_validated"])
        self.assertEqual(verdict["reproduction"]["helioloop_device"]["status"], "missing")
        self.assertEqual(verdict["accepted_designs"], [])
        self.assertFalse(any(a["tool"] == "scaps" for a in candidates(rows, p)))

    def test_projection_preserves_geometry_contacts_and_incident_power(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            project, _ = published_project(DECK, 3.67, self.protocol, folder)
            np.testing.assert_allclose([l.width_um for l in project.layers], [0.43, 0.02, 0.007])
            np.testing.assert_allclose(project.interface_s, [5400, 2 * 300 * 3 / 303])
            self.assertEqual(project.right_work_function, 4.3)
            self.assertIsNone(project.left_work_function)
            self.assertEqual(project.series, 3.67)
            self.assertEqual(project.profile_incident_power, 0.1)
            depth, gen = np.array(project.generation_profile).T
            self.assertTrue(np.all(np.diff(depth) > 0))
            self.assertTrue(np.all(gen >= 0))
            different = folder / "other.scaps"
            different.write_bytes(DECK.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "preregistered native device project"):
                published_project(different, 3.67, self.protocol, folder)

    def test_new_protocol_preserves_the_numeric_benchmark(self):
        original = json.loads(LOCK.with_name("benchmark.json").read_bytes())
        for k in ("published", "absolute_tolerances", "reference_rs_ohm_cm2", "incident_W_m2"):
            self.assertEqual(original[k], self.protocol[k])
        self.assertEqual(original["target"]["value"], self.protocol["target"]["value"])
        self.assertEqual(self.protocol["target"]["must_pass_in"], ["Solcore", "helioloop_device"])

    def test_archived_mismatch_is_specific_to_interfaces_and_optics(self):
        j = Journal(DECK.parents[1]/"evidence/device-baseline-20261210")
        self.addCleanup(j.db.close)
        rows = [r for _, _, k, r, *_ in j.events() if k == "tool_result"]
        self.assertFalse(result_summary(rows, self.protocol)["reference_validated"])
        audits = [diagnose(name, j.root, self.protocol, rows) for name in CHECKS]
        self.assertEqual([a["passed"] for a in audits], [True, True, False, False])
        self.assertEqual([a["restart_baseline"] for a in audits], [False, False, True, True])
        self.assertTrue(all(o["harmonic_understates"] for o in audits[2]["observations"][-2:]))
        self.assertTrue(any(o["field"].endswith("profile_matches") and not o["passed"]
                            for o in audits[3]["observations"]))

    def test_deck_unit_and_profile_checks_detect_individual_projection_errors(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        j = Journal(tmp)
        with closing(j.db):
            project, _ = published_project(DECK, 3.67, self.protocol, j.root)
            row = {"tool": "helioloop_device", "args": {"rs": 3.67},
                   "output": {"curve": "curve.csv"}}
            def audit(check):
                row["files"] = j.hashes([j.root/"project.json", j.root/"source.def"])
                return diagnose(check, j.root, self.protocol, [row])
            project.save(j.root/"project.json")
            for check in CHECKS:
                self.assertTrue(audit(check)["passed"], check)
            layer = project.layers[0]
            trap = replace(layer.traps[0], tau_n=layer.traps[0].tau_n*10)
            bad = replace(layer, traps=(trap,), doping=layer.doping*1e6, eg=1.31)
            generation = list(project.generation_profile)
            x, g = generation[35]
            generation[35] = (x, g*0.9)
            replace(project, layers=(bad, *project.layers[1:]),
                    generation_profile=tuple(generation)).save(j.root/"project.json")
            fields = audit("deck_parameters")
            self.assertEqual({o["field"] for o in fields["observations"] if not o["passed"]},
                             {"layers[0].doping", "layers[0].tau_n", "layers[0].eg"})
            units = audit("units_and_exponents")
            exponent = next(o for o in units["observations"] if o["field"] == "layer[0].sigma_n")
            self.assertAlmostEqual(exponent["log10_abs_ratio"], -1)
            self.assertFalse(units["passed"])
            self.assertFalse(audit("optical_generation")["passed"])
            (j.root/"source.def").write_bytes((j.root/"source.def").read_bytes().replace(
                b"6.000e-20", b"6.000e-19", 1))
            self.assertTrue(any(r["field"] == "interface recombination[0].sigma_nleft" and not r["passed"]
                                for r in audit("deck_parameters")["observations"]))
            (j.root/"source.def").write_bytes((j.root/"source.def").read_bytes().replace(
                b"[/m^3]", b"[/m]", 1))
            self.assertTrue(any(r["field"] == "layer[0].Nc.unit" and not r["passed"]
                                for r in audit("units_and_exponents")["observations"]))

    def test_catalog_projects_are_staged_by_verified_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            study = json.loads((DECK.parents[1]/"example-study.json").read_bytes())
            source = root/"device.json"
            source.write_text('{"schema": 1}', encoding="utf-8")
            deck = root/"input.scaps"
            deck.write_bytes(DECK.read_bytes())
            for case in study["cases"]:
                case.update(deck=deck.name, device_project=source.name, device_bias_sign=-1,
                            device_project_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            j = Journal(root/"run")
            try:
                path = root/"study.json"
                def load():
                    path.write_text(json.dumps(study), encoding="utf-8")
                    return load_study(j, path, hashlib.sha256(path.read_bytes()).hexdigest())
                study["cases"][0]["staged_project"] = str(source)
                with self.assertRaisesRegex(ValueError, "reserved"):
                    load()
                del study["cases"][0]["staged_project"]
                loaded = load()
                staged = Path(loaded["catalog"][study["reference_id"]]["staged_project"])
                self.assertEqual(staged.parent, j.root/"inputs")
                self.assertEqual(staged.read_bytes(), source.read_bytes())
                source.write_bytes(b"{}")
                with self.assertRaisesRegex(ValueError, "hash"):
                    load()
            finally:
                j.db.close()

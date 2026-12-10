import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from pvagent.agent import candidates
from pvagent.critic import result_summary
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

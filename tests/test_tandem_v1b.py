import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from pvagent.physics import ROOT
from pvagent.two_terminal.reference import REF, numeric_pairs, protocol


class TandemAbsorptionRevision(unittest.TestCase):
    def test_silicon_coordinate_reflection_preserves_contacts_layers_and_interfaces(self):
        from pvagent.two_terminal.scaps import render_deck, silicon_p_side_left, field
        original = render_deck("bottom", protocol("v1b"), 250)

        def parts(deck):
            _, body = deck.split("\nback contact\n")
            left, body = body.split("\nlayer\n", 1)
            body, tail = body.split("\nfront contact\n")
            right, settings = tail.split("\nworking point\n")
            chunks = [b.split("\ninterface properties\n") for b in body.split("\nlayer\n")]
            return left, right, [b[0] for b in chunks], [b[1] for b in chunks if len(b) == 2], settings

        left, right, layers, interfaces, settings = parts(original)
        mleft, mright, mlayers, minterfaces, msettings = parts(silicon_p_side_left(original))
        self.assertEqual((mleft, mright, mlayers, minterfaces), (right, left, layers[::-1], interfaces[::-1]))
        self.assertEqual(float(field(settings, "voltage V applied to").split()[0]), 1)
        self.assertEqual(float(field(msettings, "voltage V applied to").split()[0]), -1)

    def test_only_absorption_source_changed(self):
        revised = protocol("v1b")
        source = revised.pop("cssnbr3_absorption_source")
        self.assertEqual(revised, protocol("v1"))
        self.assertEqual(source, {"kind": "scaps_pure_A_from_model",
                                  "file": "Parameters CsSnBr3.material"})

    def test_pure_a_matches_native_above_gap_and_preserves_background(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                os.environ, SOLCORE_USER_DATA=tmp, MPLCONFIGDIR=tmp):
            from pvagent.two_terminal.optics import pure_a_absorption
            material = REF / protocol("v1b")["cssnbr3_absorption_source"]["file"]
            wl, native = numeric_pairs(ROOT / "tandem-reference-v1b/native-pure-A.abs").T
            above = wl <= 700
            np.testing.assert_allclose(pure_a_absorption(material, wl[above]), native[above], rtol=3e-4)
            np.testing.assert_allclose(pure_a_absorption(material, [800.]), [100.])

    def test_v1b_uses_model_and_v1_uses_extracted_table(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                os.environ, SOLCORE_USER_DATA=tmp, MPLCONFIGDIR=tmp):
            from pvagent.two_terminal.optics import simulate
            for version, current in (("v1", 4.716), ("v1b", 16.694)):
                folder = Path(tmp) / version
                folder.mkdir()
                result = simulate(protocol(version), 250, folder)
                self.assertAlmostEqual(result["metrics"]["top_absorbed_mA_cm2"], current, delta=0.001)
                self.assertLess(result["metrics"]["max_energy_residual"], 1e-8)

"""Shared fixtures: locked files, an offline HTTP double and helpers that build tool contexts."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
import pytest

warnings.filterwarnings("ignore")

from pvagent.locks import load_locks  # noqa: E402
from pvagent.physics.constants import thermal_voltage  # noqa: E402
from pvagent.physics.detailed_balance import DiodeJunction  # noqa: E402
from pvagent.tools.base import HttpError, Records, ToolContext  # noqa: E402
from pvagent.tools.registry import execute  # noqa: E402

FUTSCHER_DOI = "10.1021/acsenergylett.6b00405"

ARXIV_XML = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/2101.00001v2</id>
    <title>Optical limits of wide band gap perovskite
      top cells</title>
    <summary>We study current matching in two-terminal tandems.</summary>
    <published>2021-01-01T00:00:00Z</published>
    <author><name>A. Author</name></author>
    <author><name>B. Author</name></author>
    <arxiv:doi>10.1000/EXAMPLE.1</arxiv:doi>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/1501.00002v1</id>
    <title>An older paper</title>
    <summary>Old.</summary>
    <published>2015-01-01T00:00:00Z</published>
    <author><name>C. Author</name></author>
  </entry>
</feed>"""

S2_PAPER = {
    "paperId": "4757b53c", "title": "Efficiency Limit of Perovskite/Si Tandem Solar Cells", "year": 2016,
    "authors": [{"name": "M. Futscher"}, {"name": "B. Ehrler"}], "venue": "ACS Energy Letters",
    "externalIds": {"DOI": FUTSCHER_DOI}, "abstract": "Detailed-balance limits of perovskite/Si tandems.",
    "citationCount": 307, "url": "https://www.semanticscholar.org/paper/4757b53c",
}

OPENALEX_WORK = {
    "id": "https://openalex.org/W2528316290", "doi": f"https://doi.org/{FUTSCHER_DOI}",
    "title": "Efficiency Limit of Perovskite/Si Tandem Solar Cells", "publication_year": 2016, "cited_by_count": 329,
    "authorships": [{"author": {"display_name": "Moritz H. Futscher"}}, {"author": {"display_name": "Bruno Ehrler"}}],
    "primary_location": {"source": {"display_name": "ACS Energy Letters"}},
    "abstract_inverted_index": {"Detailed-balance": [0], "limits": [1], "of": [2], "tandems": [3]},
}

AFLOW = {
    "1 of 3": {"compound": "Cs4I12Pb4", "auid": "aflow:0244787f3f7fd3d1", "aurl": "aflowlib.duke.edu:AFLOWDATA/LIB3/x", "spacegroup_relax": 62,
               "Egap": None, "Egap_type": None, "enthalpy_formation_atom": -1.05651, "catalog": "LIB3"},
    "2 of 3": {"compound": "Cs1I3Pb1", "auid": "aflow:299f52c8f153b71b", "aurl": "aflowlib.duke.edu:AFLOWDATA/ICSD_WEB/CUB/Cs1I3Pb1_ICSD_161481",
               "spacegroup_relax": 221, "Egap": 1.4472, "Egap_type": "insulator-direct", "enthalpy_formation_atom": None, "catalog": "ICSD"},
    "3 of 3": {"compound": "Cs4I6Pb1", "auid": "aflow:ffff", "aurl": "aflowlib.duke.edu:AFLOWDATA/x", "spacegroup_relax": 167,
               "Egap": 3.1, "Egap_type": "insulator-indirect", "enthalpy_formation_atom": -1.2, "catalog": "ICSD"},
}

NOMAD = {
    "pagination": {"total": 176},
    "data": [{
        "entry_id": "nomad-entry-1",
        "results": {
            "material": {"chemical_formula_reduced": "CsI3Pb", "symmetry": {"space_group_number": 221}},
            "method": {"simulation": {"program_name": "VASP", "dft": {"xc_functional_names": ["GGA_C_PBE", "GGA_X_PBE"]}}},
            "properties": {"electronic": {"band_gap": [{"value": 2.36e-19}, {"value": 2.40e-19}]}},
        },
    }],
}


class FakeHttp:
    """Answers the literature and database endpoints from canned data; counts calls."""

    def __init__(self, s2_search: str = "rate_limited"):
        self.s2_search = s2_search
        self.calls: list[str] = []

    def _answer(self, url: str, params: dict | None):
        self.calls.append(url)
        if "arxiv.org" in url:
            return ARXIV_XML
        if "semanticscholar.org" in url:
            if "/DOI:" in url:
                return json.dumps(S2_PAPER)
            if self.s2_search == "rate_limited":
                raise HttpError('HTTP 429: {"message": "Too Many Requests"}')
            return json.dumps({"data": [S2_PAPER]})
        if "openalex.org" in url:
            return json.dumps(OPENALEX_WORK if "/doi:" in url else {"results": [OPENALEX_WORK]})
        if "aflow.org" in url:
            return json.dumps(AFLOW)
        if "nomad-lab.eu" in url:
            return json.dumps(NOMAD)
        raise HttpError(f"no canned answer for {url}")

    def get_text(self, url, **kwargs):
        return self._answer(url, kwargs.get("params"))

    def get_json(self, url, **kwargs):
        return json.loads(self._answer(url, kwargs.get("params")))

    def post_json(self, url, body, **kwargs):
        return json.loads(self._answer(url, None))


@pytest.fixture(scope="session")
def locks():
    return load_locks()


@pytest.fixture
def ctx(locks, tmp_path, monkeypatch):
    monkeypatch.delenv("MP_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    return ToolContext(locks=locks, records=Records(), run_dir=tmp_path, http=FakeHttp(), gates_passed={"G3"})


def call(ctx: ToolContext, name: str, **args):
    """Execute one tool and store its records, as the loop does."""
    outcome = execute(name, {"rationale": "test", **args}, ctx)
    if outcome.evidence:
        ctx.records.evidence.append(outcome.evidence)
    if outcome.simulation:
        ctx.records.simulations.append(outcome.simulation)
    if outcome.cross_validation:
        ctx.records.cross_validations.append(outcome.cross_validation)
    return outcome


def gather_evidence(ctx: ToolContext) -> list[str]:
    call(ctx, "search_literature", query="wide band gap perovskite tandem current matching")
    call(ctx, "query_materials_database", formula="CsPbI3")
    return [e.evidence_id for e in ctx.records.evidence]


def candidate(ctx: ToolContext, gap=1.68, thickness=550.0, arc=100.0, absorber="Cs0.25FA0.75Pb(I0.8Br0.2)3", **extra):
    ids = [e.evidence_id for e in ctx.records.evidence] or gather_evidence(ctx)
    return call(ctx, "run_simulation", mode="candidate", absorber=absorber, top_bandgap_eV=gap, top_thickness_nm=thickness,
                arc_thickness_nm=arc, evidence_ids=ids, **extra)


def write_synthetic_scaps_iv(path: Path, voltage: np.ndarray, photocurrent_mA_cm2: np.ndarray) -> None:
    """A file in the layout SCAPS writes for a single-shot I-V result. SYNTHETIC: test data, not SCAPS output."""
    jtot = -np.asarray(photocurrent_mA_cm2)  # SCAPS: current entering the left contact is positive
    lines = [
        "SCAPS output generated by a script", "SYNTHETIC FILE WRITTEN BY THE pvagent TEST SUITE - NOT A SCAPS RESULT",
        "Simulation of I-V curves", "", "Calculation under illumination", "",
        "Current reference convention: current positive when entering the left contact", "",
        "    v(V)\tjtot(mA/cm2)\tj_total_rec(mA/cm2)\tj_total_gen(mA/cm2)", "",
    ]
    lines += [f"   {v:.6f}\t   {j:.8e}\t   {0.0:.8e}\t   {0.0:.8e}" for v, j in zip(voltage, jtot)]
    j = np.asarray(photocurrent_mA_cm2)
    voc = float(np.interp(0.0, -j, voltage))
    lines += ["", "solar cell parameters deduced from calculated IV-curve:", f"Voc =\t    {voc:.6f}\tVolt",
              f"Jsc =\t   {j[0]:.8f}\tmA/cm2", "FF =\t   80.0000\t%", "eta =\t   20.0000\t%", "", "", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\r\n".join(lines), newline="")


def synthetic_subcell_curves(record, top_ideality: float | None = None, voc_shift_V: float = 0.0):
    """J-V curves of the two subcells of a Solcore record from an independent diode calculation."""
    vt = thermal_voltage(record.spec["temperature_K"])
    curves = []
    for index, junction in enumerate(record.junctions):
        n2 = junction.nonradiative_ideality
        j02 = 10.0 * junction.j02_mA_cm2
        if index == 0 and top_ideality is not None:
            # same open-circuit voltage, different ideality: what bulk SRH in a drift-diffusion solver would do
            j_nr = 10.0 * junction.photocurrent_mA_cm2 * (1.0 - junction.ere)
            n2, j02 = top_ideality, j_nr / np.expm1(junction.voc_standalone_V / (top_ideality * vt))
        diode = DiodeJunction(10.0 * junction.photocurrent_mA_cm2, 10.0 * junction.j01_mA_cm2, j02, n2)
        voltage = np.arange(0.0, junction.voc_standalone_V + 0.1, 0.005)
        current = 0.1 * diode.output_current(voltage - (voc_shift_V if index == 0 else 0.0), vt)
        curves.append((voltage, current))
    return curves

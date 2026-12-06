"""Tools and the deterministic benchmark."""

from __future__ import annotations

import pytest

from conftest import FUTSCHER_DOI, FakeHttp, call, candidate, gather_evidence
from pvagent.benchmark import evaluate_lookup, evaluate_reproduction, evaluate_screening
from pvagent.ledger import Ledger, content_hash
from pvagent.records import CrossValidationRecord, Metrics
from pvagent.tools.base import HttpClient, HttpError
from pvagent.tools.registry import ARG_MODELS, execute, tool_schemas
from pvagent.tools.web_search import _relevant


# ---------------------------------------------------------------------- literature

def test_literature_falls_back_to_openalex_when_semantic_scholar_is_rate_limited(ctx):
    out = call(ctx, "search_literature", query="perovskite silicon tandem efficiency limit")
    assert out.ok and out.summary["sources_ok"] == ["arxiv", "openalex"]
    assert "429" in out.summary["sources_failed"]["semantic_scholar"]
    dois = {r["doi"] for r in out.summary["results"]}
    assert FUTSCHER_DOI in dois and "10.1000/example.1" in dois  # DOIs are normalised to lower case
    assert out.evidence.evidence_id == "ev-0001" and out.evidence.kind == "literature"


def test_literature_uses_semantic_scholar_when_available_and_filters_by_year(ctx):
    ctx.http = FakeHttp(s2_search="ok")
    out = call(ctx, "search_literature", query="tandem limit", year_from=2018)
    assert out.summary["sources_ok"] == ["arxiv", "semantic_scholar"]
    assert all(r["year"] >= 2018 for r in out.summary["results"] if r["source"] == "arxiv")


def test_doi_lookup(ctx):
    out = call(ctx, "search_literature", query="x", doi=f"https://doi.org/{FUTSCHER_DOI.upper()}")
    assert out.ok and out.evidence.items[0].doi == FUTSCHER_DOI


def test_literature_reports_total_failure_without_inventing_results(ctx):
    class Down:
        def get_text(self, *a, **k):
            raise HttpError("network unreachable")

        get_json = post_json = get_text

    ctx.http = Down()
    out = call(ctx, "search_literature", query="anything")
    assert not out.ok and out.evidence is None and "no literature source" in out.error
    assert ctx.records.evidence == []


# ----------------------------------------------------------------------- databases

def test_database_lookup_reports_known_compound_and_missing_key(ctx):
    out = call(ctx, "query_materials_database", formula="CsPbI3")
    assert out.ok and out.summary["already_known"] is True
    assert out.summary["sources_ok"] == ["nomad", "aflow"]
    assert "MP_API_KEY" in out.summary["sources_failed"]["materials_project"]
    aflow = [i for i in out.evidence.items if i.source == "aflow"]
    assert [i.item_id for i in aflow] == ["aflow:299f52c8f153b71b", "aflow:0244787f3f7fd3d1"]  # other stoichiometries filtered out
    assert aflow[0].data["band_gap_eV"] == 1.4472
    nomad = next(i for i in out.evidence.items if i.source == "nomad")
    assert nomad.data["band_gap_eV"] == pytest.approx(1.473, abs=0.001) and "PBE" in nomad.data["method"]
    assert out.summary["entries_matching_per_database"]["nomad"] == 176


def test_database_refuses_alloys_and_requires_one_selector(ctx):
    alloy = call(ctx, "query_materials_database", formula="Cs0.25FA0.75Pb(I0.8Br0.2)3")
    assert not alloy.ok and "end members" in alloy.error
    both = execute("query_materials_database", {"rationale": "t", "formula": "CsPbI3", "elements": ["Cs"]}, ctx)
    assert not both.ok and "invalid arguments" in both.error


def test_web_search_relevance_filter():
    assert _relevant("perovskite silicon tandem record", "Perovskite/silicon tandem hits 35 %", "new record")
    assert not _relevant("perovskite silicon tandem record", "Toyota of Seattle", "new and used cars")


# ---------------------------------------------------------------------- simulation

def test_candidate_needs_evidence_gates_and_locked_losses(ctx):
    no_evidence = call(ctx, "run_simulation", mode="candidate", absorber="CsPbI3", top_bandgap_eV=1.73, top_thickness_nm=500, arc_thickness_nm=100)
    assert not no_evidence.ok and "check what is already known" in no_evidence.error
    ids = gather_evidence(ctx)
    override = call(ctx, "run_simulation", mode="candidate", absorber="CsPbI3", top_bandgap_eV=1.73, top_thickness_nm=500,
                    arc_thickness_nm=100, evidence_ids=ids, ere_top=0.5)
    assert not override.ok and "fixed by the locked screening model" in override.error
    outside = call(ctx, "run_simulation", mode="candidate", absorber="CsPbI3", top_bandgap_eV=1.90, top_thickness_nm=500,
                   arc_thickness_nm=100, evidence_ids=ids)
    assert not outside.ok and "outside the locked design space" in outside.error
    unknown = call(ctx, "run_simulation", mode="candidate", absorber="CsPbI3", top_bandgap_eV=1.73, top_thickness_nm=500,
                   arc_thickness_nm=100, evidence_ids=["ev-9999"])
    assert not unknown.ok and "does not exist" in unknown.error
    ctx.gates_passed.clear()
    locked = candidate(ctx)
    assert not locked.ok and "must first reproduce published results" in locked.error
    assert ctx.records.simulations == []


def test_cited_database_lookup_must_concern_the_absorber(ctx):
    call(ctx, "search_literature", query="tin perovskite")
    ctx.http = FakeHttp()
    call(ctx, "query_materials_database", elements=["Si"])
    out = call(ctx, "run_simulation", mode="candidate", absorber="CsPbI3", top_bandgap_eV=1.73, top_thickness_nm=500,
               arc_thickness_nm=100, evidence_ids=[e.evidence_id for e in ctx.records.evidence])
    assert not out.ok and "none of the cited database lookups concerns this absorber" in out.error


def test_candidate_record_and_diagnostics(ctx):
    out = candidate(ctx)
    assert out.ok and out.simulation.plausible and out.simulation.screening_model_id == "SM-1"
    assert out.summary["current_matching"]["limiting_subcell"] in ("top", "bottom")
    assert set(out.simulation.spec) == {"architecture", "fidelity", "temperature_K", "top_bandgap_eV", "top_thickness_nm", "arc_thickness_nm"}
    assert "Not experimentally validated" in out.simulation.claim_label
    assert (ctx.run_dir / out.simulation.artifacts["iv"]).is_file() and (ctx.run_dir / out.simulation.artifacts["spectra"]).is_file()
    wrong_gap = candidate(ctx, gap=1.80, absorber="MAPbI3")
    assert any("differs from 1.57 eV" in w for w in wrong_gap.simulation.warnings)
    assert any("outside 1.56-1.68 eV" in w for w in wrong_gap.simulation.warnings)


def test_reference_case_runs_exactly_as_published(ctx):
    out = call(ctx, "run_simulation", mode="reference_case", reference_case_id="futscher2016_2T_1.73eV", top_bandgap_eV=1.9, ere_top=0.1)
    assert out.ok and out.simulation.spec["top_bandgap_eV"] == 1.73 and "ere_top" not in out.simulation.spec
    assert out.summary["published"] == {"pce_percent": 45.1}
    assert not call(ctx, "run_simulation", mode="reference_case", reference_case_id="nope").ok


def test_tool_schemas_and_argument_validation(ctx):
    names = [s["function"]["name"] for s in tool_schemas()]
    assert names == list(ARG_MODELS) and "halt_investigation" in names
    assert all("rationale" in s["function"]["parameters"]["required"] for s in tool_schemas())
    assert not any("success" in n or "finish" in n for n in names)  # no tool can declare success
    assert not execute("declare_success", {}, ctx).ok
    assert "invalid arguments" in execute("run_simulation", {"rationale": "t", "mode": "wishful"}, ctx).error


# ----------------------------------------------------------------------- benchmark

def test_lookup_benchmark(ctx, locks):
    ids = [c["id"] for c in locks.cases["lookup_cases"]]
    assert evaluate_lookup(locks, ctx.records, ids).status == "NOT_MET"
    call(ctx, "search_literature", query="x", doi=FUTSCHER_DOI)
    assert evaluate_lookup(locks, ctx.records, ids).status == "NOT_MET"
    call(ctx, "query_materials_database", formula="CsPbI3", database="aflow")
    verdict = evaluate_lookup(locks, ctx.records, ids)
    assert verdict.status == "MET" and verdict.stop


def test_reproduction_benchmark_rejects_doctored_and_missing_records(ctx, locks):
    case_id = "futscher2016_2T_1.73eV"
    assert evaluate_reproduction(locks, ctx.records, [case_id]).status == "NOT_MET"
    call(ctx, "run_simulation", mode="reference_case", reference_case_id=case_id)
    assert evaluate_reproduction(locks, ctx.records, [case_id]).status == "MET"
    record = ctx.records.simulations[0]
    # a record claiming the case id but run with other inputs
    ctx.records.simulations[0] = record.model_copy(update={"spec": {**record.spec, "top_bandgap_eV": 1.70},
                                                           "spec_sha256": content_hash({**record.spec, "top_bandgap_eV": 1.70})})
    assert "not run with the published specification" in evaluate_reproduction(locks, ctx.records, [case_id]).checks[0]["detail"]
    # a record whose number was edited
    ctx.records.simulations[0] = record.model_copy(update={"metrics": record.metrics.model_copy(update={"pce_percent": 44.0})})
    assert evaluate_reproduction(locks, ctx.records, [case_id]).status == "NOT_MET"


def test_screening_benchmark_states(ctx, locks):
    gates = {"G3"}
    assert evaluate_screening(locks, ctx.records, gates).status == "NOT_MET"
    weak = candidate(ctx, gap=1.57, thickness=500.0, absorber="MAPbI3").simulation
    verdict = evaluate_screening(locks, ctx.records, gates)
    assert verdict.status == "NOT_MET" and not verdict.stop and verdict.gap == pytest.approx(30.0 - weak.metrics.pce_percent)
    # exploration with ideal material clears 30 % but can never count
    ideal = call(ctx, "run_simulation", mode="exploration", fidelity="tmm", top_bandgap_eV=1.68, top_thickness_nm=550, arc_thickness_nm=100, ere_top=1.0)
    assert ideal.simulation.metrics.pce_percent > 30.0
    assert evaluate_screening(locks, ctx.records, gates).status == "NOT_MET"
    good = candidate(ctx).simulation
    assert good.metrics.pce_percent >= 30.0
    verdict = evaluate_screening(locks, ctx.records, gates)
    assert (verdict.status, verdict.stop, verdict.target_met) == ("MET_SOLCORE_ONLY", False, True)
    assert good.record_id in verdict.next_required
    # the same records without the reproduction gate are worthless
    assert evaluate_screening(locks, ctx.records, set()).status == "NOT_MET"

    def xval(status, meets=None):
        metrics = Metrics(**good.metrics.model_dump()) if status != "prepared" else None
        return CrossValidationRecord(xval_id="xv", simulation_record_id=good.record_id, status=status, scaps_metrics=metrics, meets_threshold=meets)

    ctx.records.cross_validations.append(xval("prepared"))
    verdict = evaluate_screening(locks, ctx.records, gates)
    assert (verdict.status, verdict.stop) == ("MET_SOLCORE_ONLY", True) and "Not cross-validated" in verdict.reason
    ctx.records.cross_validations.append(xval("agrees", meets=False))
    verdict = evaluate_screening(locks, ctx.records, gates)
    assert (verdict.status, verdict.stop, verdict.target_met) == ("CROSS_VALIDATION_FAILED", False, False)
    ctx.records.cross_validations.append(xval("agrees", meets=True))
    verdict = evaluate_screening(locks, ctx.records, gates)
    assert (verdict.status, verdict.stop) == ("CROSS_VALIDATED", True)


def test_implausible_candidate_cannot_count(ctx, locks):
    good = candidate(ctx).simulation
    guards = [g.model_copy(update={"passed": False}) if g.name == "optical_energy_conserved" else g for g in good.guards]
    ctx.records.simulations[-1] = good.model_copy(update={"guards": guards, "plausible": False})
    verdict = evaluate_screening(locks, ctx.records, {"G3"})
    assert verdict.status == "NOT_MET" and "plausibility guards failed" in verdict.checks[-1]["ineligible_because"][0]


# -------------------------------------------------------------------------- ledger

def test_ledger_detects_tampering(tmp_path):
    ledger = Ledger(tmp_path / "ledger.jsonl")
    for i in range(3):
        ledger.append("note", {"i": i})
    assert ledger.verify() == (True, "ok")
    assert Ledger(tmp_path / "ledger.jsonl").append("note", {"i": 3})["seq"] == 4
    text = (tmp_path / "ledger.jsonl").read_text().replace('"i":1', '"i":7')
    (tmp_path / "ledger.jsonl").write_text(text)
    ok, detail = Ledger(tmp_path / "ledger.jsonl").verify()
    assert not ok and "entry 2" in detail


def test_http_client_offline_mode_uses_only_stored_answers(tmp_path):
    client = HttpClient(tmp_path, mode="offline")
    with pytest.raises(HttpError):
        client.get_text("https://example.invalid/x")
    key = content_hash({"m": "GET", "u": "https://example.invalid/x", "p": None, "b": None})
    (tmp_path / f"{key}.json").write_text('{"text": "stored"}')
    assert client.get_text("https://example.invalid/x") == "stored"

"""Simulation tool: the only source of new device numbers in the loop.

Three modes keep honest work and wishful work apart:

* reference_case - a published case from the locked catalog, run exactly as published;
* candidate      - a device for the locked target; every loss parameter comes from the
                   locked screening model and cannot be overridden;
* exploration    - free what-if runs for understanding; never eligible for the target.
"""

from __future__ import annotations

import csv
from typing import Literal

from pydantic import BaseModel, Field

from ..engine.solcore_engine import engine_version, run_detailed_balance, run_tmm
from ..ledger import content_hash
from ..physics.guards import evaluate_guards
from ..physics.perovskite import B_SITE, X_SITE, CompositionError, elements_of, empirical_bandgap
from ..records import JunctionResult, Metrics, SimulationRecord
from .base import ToolContext, ToolOutcome

LOSS_OVERRIDES = (
    "ere_top", "ere_bottom", "nonradiative_ideality_top", "nonradiative_ideality_bottom",
    "j0_bottom_fA_cm2", "series_resistance_ohm_cm2",
)
BANDGAP_WARN_EV = 0.05
SHIFT_VALIDATED_EV = (1.56, 1.68)  # Manzoor et al. 2018


class RunSimulationArgs(BaseModel):
    rationale: str = Field(description="One or two sentences of device physics: what you expect this run to show and why.")
    mode: Literal["reference_case", "candidate", "exploration"] = Field(
        description="reference_case: reproduce a published case. candidate: a device for the locked target (loss parameters fixed). "
                    "exploration: a what-if run that can never count toward the target."
    )
    reference_case_id: str | None = Field(default=None, description="For mode=reference_case: an id from the published-case catalog.")
    fidelity: Literal["detailed_balance", "tmm"] = Field(
        default="tmm", description="detailed_balance: step absorbers (limits). tmm: planar stack with measured optical constants."
    )
    architecture: Literal["single_junction", "tandem_2T", "tandem_4T"] = "tandem_2T"
    absorber: str | None = Field(default=None, description="Top-absorber composition, e.g. 'Cs0.25FA0.75Pb(I0.8Br0.2)3'. Required for candidates.")
    top_bandgap_eV: float | None = Field(default=None, gt=0.5, lt=3.5)
    top_thickness_nm: float | None = Field(default=None, gt=0, description="tmm only.")
    arc_thickness_nm: float | None = Field(default=None, ge=0, description="tmm only: MgF2 antireflection coating thickness.")
    evidence_ids: list[str] = Field(
        default_factory=list,
        description="Evidence ids (from earlier lookups) supporting this absorber and its band gap. Candidates need at least one database and one literature lookup.",
    )
    # detailed_balance fields
    bandgap_eV: float | None = Field(default=None, gt=0.3, lt=4.0, description="detailed_balance, single junction.")
    bottom_bandgap_eV: float | None = Field(default=None, gt=0.3, lt=3.0, description="detailed_balance tandems; default 1.12.")
    top_absorptance: float | None = Field(default=None, gt=0, le=1, description="detailed_balance tandems: grey absorptance of the top cell.")
    emission: Literal["front_only", "both_sides"] | None = Field(default=None, description="detailed_balance: emission geometry; default front_only.")
    temperature_K: float | None = Field(default=None, gt=200, lt=400)
    # loss parameters: exploration only
    ere_top: float | None = Field(default=None, gt=0, le=1, description="exploration only.")
    ere_bottom: float | None = Field(default=None, gt=0, le=1, description="exploration only.")
    nonradiative_ideality_top: float | None = Field(default=None, ge=1, le=2, description="exploration only.")
    nonradiative_ideality_bottom: float | None = Field(default=None, ge=1, le=2, description="exploration only.")
    j0_bottom_fA_cm2: float | None = Field(default=None, gt=0, description="exploration only (tmm): silicon total saturation current.")
    series_resistance_ohm_cm2: float | None = Field(default=None, ge=0, le=50, description="exploration only.")


class Refusal(Exception):
    """The request breaks a rule of its mode; nothing was simulated."""


def _check_candidate(args: RunSimulationArgs, ctx: ToolContext) -> list[str]:
    target = ctx.locks.target
    rules, space = target["eligibility"], target["design_space"]
    if args.fidelity != rules["fidelity"] or args.architecture != rules["architecture"]:
        raise Refusal(f"candidates for this target use fidelity={rules['fidelity']} and architecture={rules['architecture']}")
    overridden = [name for name in LOSS_OVERRIDES if getattr(args, name) is not None]
    if overridden or args.temperature_K is not None:
        raise Refusal(
            "loss parameters and temperature of a candidate are fixed by the locked screening model "
            f"({rules['screening_model_id']}); remove {overridden or ['temperature_K']} or use mode='exploration'"
        )
    missing = [n for n in ("absorber", "top_bandgap_eV", "top_thickness_nm", "arc_thickness_nm") if getattr(args, n) is None]
    if missing:
        raise Refusal(f"a candidate needs {missing}")
    for name in ("top_bandgap_eV", "top_thickness_nm", "arc_thickness_nm"):
        low, high = space[name]["min"], space[name]["max"]
        if not low <= getattr(args, name) <= high:
            raise Refusal(f"{name}={getattr(args, name)} is outside the locked design space [{low}, {high}]")
    try:
        absorber_elements = elements_of(args.absorber)
    except CompositionError as exc:
        raise Refusal(f"give the absorber as a composition formula ({exc})") from exc

    cited = {"materials_database": [], "literature": []}
    for evidence_id in args.evidence_ids:
        record = ctx.records.evidence_by_id(evidence_id)
        if record is None:
            raise Refusal(f"evidence id {evidence_id!r} does not exist in this campaign")
        if record.kind in cited:
            cited[record.kind].append(record)
    need_db, need_lit = rules["min_cited_materials_database_lookups"], rules["min_cited_literature_lookups"]
    if len(cited["materials_database"]) < need_db or len(cited["literature"]) < need_lit:
        raise Refusal(
            f"a candidate must cite at least {need_db} materials-database lookup and {need_lit} literature lookup "
            "made earlier in this campaign: check what is already known before computing"
        )
    relevant = False
    for record in cited["materials_database"]:
        queried = set(record.query.get("elements") or [])
        if queried & absorber_elements & B_SITE and queried & absorber_elements & X_SITE:
            relevant = True
    if not relevant:
        raise Refusal(
            "none of the cited database lookups concerns this absorber: at least one must share its metal and a halide "
            f"(absorber elements: {sorted(absorber_elements)})"
        )
    warnings = []
    if not rules["required_gates"] or set(rules["required_gates"]) <= ctx.gates_passed:
        pass
    elif ctx.allow_candidates_without_gates:
        warnings.append(f"GATE OVERRIDE: required gates {rules['required_gates']} have not passed; this record is not eligible for the target")
    else:
        raise Refusal(
            f"candidate runs are locked until gates {rules['required_gates']} pass: the pipeline must first reproduce published results"
        )
    return warnings


def _spec_from_args(args: RunSimulationArgs, ctx: ToolContext) -> tuple[dict, dict | None]:
    """Engine spec, plus the screening model when the run is on the planar stack."""
    if args.mode == "reference_case":
        if not args.reference_case_id:
            raise Refusal("mode='reference_case' needs reference_case_id; ids: " + ", ".join(c["id"] for c in ctx.locks.cases["cases"]))
        try:
            case = ctx.locks.case(args.reference_case_id)
        except KeyError:
            raise Refusal("unknown reference_case_id; ids: " + ", ".join(c["id"] for c in ctx.locks.cases["cases"])) from None
        return {"architecture": case["architecture"], "fidelity": "detailed_balance", **case["spec"]}, None

    overrides = {name: getattr(args, name) for name in LOSS_OVERRIDES if getattr(args, name) is not None}
    if args.fidelity == "tmm":
        if args.architecture != "tandem_2T":
            raise Refusal("the tmm stack is a two-terminal tandem")
        missing = [n for n in ("top_bandgap_eV", "top_thickness_nm", "arc_thickness_nm") if getattr(args, n) is None]
        if missing:
            raise Refusal(f"a tmm run needs {missing}")
        if not 1.45 <= args.top_bandgap_eV <= 1.95:
            raise Refusal("the bundled perovskite optical data can only be shifted to band gaps between 1.45 and 1.95 eV")
        spec = {
            "architecture": "tandem_2T", "fidelity": "tmm",
            "top_bandgap_eV": args.top_bandgap_eV, "top_thickness_nm": args.top_thickness_nm,
            "arc_thickness_nm": args.arc_thickness_nm, "temperature_K": args.temperature_K or 298.15, **overrides,
        }
        return spec, ctx.locks.target["screening_model"]

    spec = {"architecture": args.architecture, "fidelity": "detailed_balance",
            "temperature_K": args.temperature_K or 298.15, "emission": args.emission or "front_only"}
    if args.architecture == "single_junction":
        gap = args.bandgap_eV or args.top_bandgap_eV
        if gap is None:
            raise Refusal("a single-junction detailed-balance run needs bandgap_eV")
        spec["bandgap_eV"] = gap
        if "ere_top" in overrides:
            spec["ere"] = overrides.pop("ere_top")
        if "nonradiative_ideality_top" in overrides:
            spec["nonradiative_ideality"] = overrides.pop("nonradiative_ideality_top")
    else:
        if args.top_bandgap_eV is None:
            raise Refusal("a tandem detailed-balance run needs top_bandgap_eV")
        spec.update(top_bandgap_eV=args.top_bandgap_eV, bottom_bandgap_eV=args.bottom_bandgap_eV or 1.12,
                    top_absorptance=args.top_absorptance or 1.0)
    overrides.pop("j0_bottom_fA_cm2", None)
    spec.update(overrides)
    return spec, None


def _write_artifacts(ctx: ToolContext, record_id: str, result: dict) -> dict[str, str]:
    folder = ctx.artifact_dir(f"artifacts/{record_id}")
    paths: dict[str, str] = {}
    curves = result["iv"].get("subcells") or [result["iv"]]
    for index, curve in enumerate(curves):
        path = folder / ("iv.csv" if len(curves) == 1 else f"iv_subcell{index + 1}.csv")
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["voltage_V", "current_mA_cm2"])
            for v, j in zip(curve["voltage_V"][::4], curve["current_A_m2"][::4]):
                writer.writerow([f"{v:.5f}", f"{0.1 * j:.6f}"])
        paths[path.stem] = str(path.relative_to(ctx.run_dir))
    spectra = result.get("spectra")
    if spectra:
        path = folder / "spectra.csv"
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["wavelength_nm", "eqe_top", "eqe_bottom", "reflectance"])
            for row in zip(spectra["wavelength_nm"], spectra["eqe_top"], spectra["eqe_bottom"], spectra["reflectance"]):
                writer.writerow([f"{row[0]:.1f}", *(f"{x:.6f}" for x in row[1:])])
        paths["spectra"] = str(path.relative_to(ctx.run_dir))
    return paths


def run_simulation(args: RunSimulationArgs, ctx: ToolContext) -> ToolOutcome:
    warnings: list[str] = []
    try:
        if args.mode == "candidate":
            warnings += _check_candidate(args, ctx)
        spec, model = _spec_from_args(args, ctx)
        result = run_tmm(spec, model) if spec["fidelity"] == "tmm" else run_detailed_balance(spec)
    except Refusal as exc:
        return ToolOutcome(tool="run_simulation", ok=False, error=f"not simulated: {exc}")
    except (ValueError, KeyError, FloatingPointError) as exc:
        return ToolOutcome(tool="run_simulation", ok=False, error=f"simulation failed: {type(exc).__name__}: {exc}")

    architecture = spec["architecture"]
    guards = evaluate_guards(architecture, result)
    candidate = None
    if args.absorber:
        candidate = {"absorber": args.absorber, "top_bandgap_eV": args.top_bandgap_eV}
        relation = empirical_bandgap(args.absorber)
        if relation and args.top_bandgap_eV:
            candidate["empirical_bandgap"] = relation
            if abs(relation["bandgap_eV"] - args.top_bandgap_eV) > BANDGAP_WARN_EV:
                warnings.append(
                    f"band gap {args.top_bandgap_eV:.2f} eV differs from {relation['bandgap_eV']:.2f} eV expected for this composition ({relation['relation']})"
                )
    if spec["fidelity"] == "tmm" and not SHIFT_VALIDATED_EV[0] <= spec["top_bandgap_eV"] <= SHIFT_VALIDATED_EV[1]:
        warnings.append(
            "optical constants were shifted to a band gap outside 1.56-1.68 eV, the range in which the shift method was validated (Manzoor 2018)"
        )

    record_id = f"sim-{len(ctx.records.simulations) + 1:04d}"
    record = SimulationRecord(
        record_id=record_id,
        engine_version=engine_version(),
        mode=args.mode,
        architecture=architecture,
        fidelity=spec["fidelity"],
        reference_case_id=args.reference_case_id if args.mode == "reference_case" else None,
        screening_model_id=ctx.locks.target["screening_model"]["id"] if args.mode == "candidate" else None,
        spec=spec,
        spec_sha256=content_hash(spec),
        candidate=candidate,
        evidence_ids=list(args.evidence_ids),
        metrics=Metrics(**result["metrics"]),
        junctions=[JunctionResult(**{k: v for k, v in j.items() if k != "material"}) for j in result["junctions"]],
        optics=result.get("optics"),
        guards=guards,
        plausible=all(g.passed for g in guards),
        warnings=warnings,
        artifacts=_write_artifacts(ctx, record_id, result),
    )

    junctions = result["junctions"]
    summary: dict = {
        "record_id": record_id,
        "mode": args.mode,
        "fidelity": spec["fidelity"],
        "architecture": architecture,
        "metrics": {k: (round(v, 4) if v is not None else None) for k, v in result["metrics"].items()},
        "subcells": [
            {
                "name": j["name"],
                "photocurrent_mA_cm2": round(j["photocurrent_mA_cm2"], 3),
                "voc_V": round(j["voc_standalone_V"], 4),
                "radiative_limit_voc_V": round(j["voc_radiative_V"], 4),
                "nonradiative_voltage_loss_V": round(j["voc_radiative_V"] - j["voc_standalone_V"], 4),
            }
            for j in junctions
        ],
        "plausible": record.plausible,
        "failed_guards": [{"name": g.name, "detail": g.detail} for g in guards if not g.passed],
        "warnings": warnings,
    }
    if len(junctions) == 2 and architecture == "tandem_2T":
        currents = [j["photocurrent_mA_cm2"] for j in junctions]
        summary["current_matching"] = {
            "limiting_subcell": junctions[currents.index(min(currents))]["name"],
            "mismatch_percent": round(100.0 * (max(currents) - min(currents)) / min(currents), 2),
        }
    if result.get("optics"):
        summary["photon_budget_mA_cm2_300_1200nm"] = result["optics"]["photon_current_budget_mA_cm2"]
    if args.mode == "reference_case":
        case = ctx.locks.case(args.reference_case_id)
        summary["published"] = case["published"]
        summary["source"] = ctx.locks.cases["sources"][case["source"]]["citation"]
    return ToolOutcome(tool="run_simulation", ok=True, summary=summary, simulation=record)

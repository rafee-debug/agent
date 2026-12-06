"""Objectives: what a campaign is asked to achieve and how the benchmark judges it."""

from __future__ import annotations

from dataclasses import dataclass

from ..benchmark import Verdict, evaluate_lookup, evaluate_reproduction, evaluate_screening
from ..locks import Locks
from ..tools.base import Records

OBJECTIVE_NAMES = ("lookup", "reproduction", "screening")


@dataclass(frozen=True)
class Objective:
    name: str
    title: str
    case_ids: tuple[str, ...]
    max_steps: int
    max_candidate_simulations: int | None = None

    def evaluate(self, locks: Locks, records: Records, gates_passed: set[str]) -> Verdict:
        if self.name == "lookup":
            return evaluate_lookup(locks, records, list(self.case_ids))
        if self.name == "reproduction":
            return evaluate_reproduction(locks, records, list(self.case_ids))
        return evaluate_screening(locks, records, gates_passed)

    def describe(self, locks: Locks) -> str:
        """The objective as the model reads it. Built from the locked files only."""
        if self.name == "lookup":
            lines = ["Retrieve these known published items through the tools. The benchmark checks that a tool returned each one."]
            for case_id in self.case_ids:
                case = locks.lookup_case(case_id)
                lines.append(f"- {case_id}: {case['description']} Expected: {case['expected']}.")
            return "\n".join(lines)
        if self.name == "reproduction":
            lines = [
                "Reproduce these published results with reference-case simulations. The benchmark compares every published "
                f"metric with the simulated one within fixed tolerances {locks.cases['default_tolerances']}.",
            ]
            for case_id in self.case_ids:
                case = locks.case(case_id)
                source = locks.cases["sources"][case["source"]]["citation"].split(",")[0]
                lines.append(f"- {case_id} ({case['architecture']}; {source}): published {case['published']}")
            return "\n".join(lines)
        target = locks.target
        criterion, space, xval = target["primary_criterion"], target["design_space"], target["cross_validation"]
        electrical = target["screening_model"]["electrical"]
        stack = ", ".join(
            f"{layer['material']}" + (f" {layer['thickness_nm']} nm" if "thickness_nm" in layer else "")
            for layer in target["screening_model"]["optics"]["stack_top_to_bottom"]
        )
        return "\n".join([
            target["statement"],
            f"Primary criterion: {criterion['metric']} {criterion['operator']} {criterion['threshold']}.",
            "A record counts only if it is a candidate-mode tmm simulation of a two-terminal tandem inside the design space, "
            "passes every plausibility guard and cites at least one materials-database lookup and one literature lookup.",
            "Design space: " + "; ".join(f"{name} from {b['min']} to {b['max']}" for name, b in space.items()) + ".",
            f"Fixed planar stack, top to bottom: {stack}.",
            f"Fixed losses (screening model {target['screening_model']['id']}): top cell ERE {electrical['top_subcell']['ere']}, "
            f"non-radiative ideality {electrical['top_subcell']['nonradiative_ideality']}; silicon total saturation current "
            f"{electrical['bottom_subcell']['total_saturation_current_fA_cm2']} fA/cm2; series resistance "
            f"{electrical['series_resistance_ohm_cm2']} ohm cm2.",
            f"Cross-validation: {xval['confirmation_rule']}. Tolerances: {xval['agreement_tolerances']}.",
            f"Label for every statement about results: {target['claim_label']}",
        ])


def make_objective(name: str, locks: Locks, case_ids: list[str] | None = None, max_steps: int | None = None) -> Objective:
    if name == "lookup":
        ids = tuple(case_ids or [c["id"] for c in locks.cases["lookup_cases"]])
        return Objective(name, "Retrieve known published items", ids, max_steps or 8)
    if name == "reproduction":
        ids = tuple(case_ids or [c["id"] for c in locks.cases["cases"]])
        return Objective(name, "Reproduce published detailed-balance results", ids, max_steps or len(ids) + 8)
    if name == "screening":
        budget = locks.target["budget"]
        return Objective(name, locks.target["target_id"], (), max_steps or budget["max_steps"], budget["max_candidate_simulations"])
    raise ValueError(f"unknown objective {name!r}; choose from {OBJECTIVE_NAMES}")

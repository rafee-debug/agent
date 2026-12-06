"""The toolbox: argument schemas, model-facing descriptions and dispatch."""

from __future__ import annotations

from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError

from .base import ToolContext, ToolOutcome
from .literature import SearchLiteratureArgs, search_literature
from .materials_db import QueryMaterialsDatabaseArgs, query_materials_database
from .scaps import ScapsCrossValidationArgs, scaps_cross_validation
from .simulation import RunSimulationArgs, run_simulation
from .web_search import WebSearchArgs, web_search


class HaltInvestigationArgs(BaseModel):
    rationale: str = Field(description="The evidence, with record or evidence ids, that makes continuing pointless.")
    category: Literal["target_unreachable", "no_reasoned_next_step", "tools_unavailable", "other"] = Field(
        description="target_unreachable: physics bounds the result below the target. no_reasoned_next_step: remaining options "
                    "would be blind iteration. tools_unavailable: required tools keep failing."
    )


def _halt(args: HaltInvestigationArgs) -> ToolOutcome:
    return ToolOutcome(
        tool="halt_investigation", ok=True, halt={"category": args.category, "rationale": args.rationale},
        summary={"halted": True, "note": "Halting ends the campaign as NOT MET unless the benchmark already says otherwise."},
    )


DESCRIPTIONS: dict[str, str] = {
    "search_literature": (
        "Search published work on arXiv and Semantic Scholar (OpenAlex when Semantic Scholar is unavailable), or fetch one "
        "paper by DOI. Returns titles, venues, years, DOIs and abstracts with an evidence id. Use it first, to learn what is "
        "already known and to find values that must be reproduced."
    ),
    "query_materials_database": (
        "Look up a stoichiometric compound or an element set in the Materials Project, NOMAD and AFLOW. Returns known entries "
        "with space group, DFT band gap, formation energy and stability data where available, with an evidence id. Use it to "
        "check that a material and its properties are already known before spending a simulation on it."
    ),
    "web_search": (
        "General web search. A fallback for when the literature and database tools return nothing useful. Web pages are the "
        "weakest evidence."
    ),
    "run_simulation": (
        "Run the Solcore device simulator and get efficiency, Voc, Jsc, FF and per-subcell diagnostics. mode='reference_case' "
        "reproduces a published case from the locked catalog; mode='candidate' evaluates a device for the locked target with "
        "all loss parameters fixed (needs evidence_ids from earlier lookups); mode='exploration' is a free what-if run that "
        "never counts. This is the only source of new device numbers."
    ),
    "scaps_cross_validation": (
        "Independent drift-diffusion check with SCAPS-1D for a candidate that already meets the target in Solcore. "
        "action='prepare' writes the SCAPS job package; action='ingest' parses SCAPS .iv results and compares them with the "
        "Solcore record against the locked tolerances. SCAPS itself runs outside this system."
    ),
    "halt_investigation": (
        "Stop the campaign without success when continuing would not be justified. You cannot declare success: only the "
        "deterministic benchmark can."
    ),
}

ARG_MODELS: dict[str, type[BaseModel]] = {
    "search_literature": SearchLiteratureArgs,
    "query_materials_database": QueryMaterialsDatabaseArgs,
    "web_search": WebSearchArgs,
    "run_simulation": RunSimulationArgs,
    "scaps_cross_validation": ScapsCrossValidationArgs,
    "halt_investigation": HaltInvestigationArgs,
}
TOOL_NAMES = tuple(ARG_MODELS)


def execute(name: str, raw_args: dict[str, Any], ctx: ToolContext) -> ToolOutcome:
    """Validate arguments, run one tool, return its outcome. Never raises for bad model input."""
    if name not in ARG_MODELS:
        return ToolOutcome(tool=name, ok=False, error=f"unknown tool {name!r}; available: {', '.join(TOOL_NAMES)}")
    try:
        args = ARG_MODELS[name](**(raw_args or {}))
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        return ToolOutcome(tool=name, ok=False, error=f"invalid arguments: {problems}")
    records = ctx.records
    if name == "search_literature":
        return search_literature(args, ctx, f"ev-{len(records.evidence) + 1:04d}")
    if name == "query_materials_database":
        return query_materials_database(args, ctx, f"ev-{len(records.evidence) + 1:04d}")
    if name == "web_search":
        return web_search(args, ctx, f"ev-{len(records.evidence) + 1:04d}")
    if name == "run_simulation":
        return run_simulation(args, ctx)
    if name == "scaps_cross_validation":
        return scaps_cross_validation(args, ctx, f"xv-{len(records.cross_validations) + 1:04d}")
    return _halt(args)


def tool_schemas() -> list[dict]:
    """OpenAI-style function schemas, accepted by LangChain's bind_tools for every provider."""
    from langchain_core.tools import StructuredTool
    from langchain_core.utils.function_calling import convert_to_openai_tool

    def unused(**_: Any) -> None:  # execution happens in the graph, not through LangChain
        return None

    return [
        convert_to_openai_tool(StructuredTool.from_function(func=unused, name=name, description=DESCRIPTIONS[name], args_schema=model))
        for name, model in ARG_MODELS.items()
    ]


Executor = Callable[[str, dict[str, Any], ToolContext], ToolOutcome]

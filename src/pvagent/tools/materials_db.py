"""Materials-database lookup: Materials Project, NOMAD and AFLOW.

Purpose in the loop: find out whether a compound and its basic properties are
already known before any new computation is spent on it. Band gaps returned
here are DFT values, not optical gaps.
"""

from __future__ import annotations

import os
import re
from math import gcd
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from ..physics.perovskite import CompositionError, hill_formula, reduced_integer_formula
from ..records import EvidenceItem, EvidenceRecord
from .base import HttpClient, HttpError, ToolContext, ToolOutcome

MP_URL = "https://api.materialsproject.org/materials/summary/"
NOMAD_URL = "https://nomad-lab.eu/prod/v1/api/v1/entries/query"
AFLOW_URL = "https://aflow.org/API/aflux/"
JOULE_PER_EV = 1.602176634e-19
DFT_NOTE = (
    "Band gaps are DFT values with the functional listed per entry. Semi-local functionals (PBE) "
    "underestimate optical gaps, and for lead halides neglecting spin-orbit coupling partly cancels that error."
)


class QueryMaterialsDatabaseArgs(BaseModel):
    rationale: str = Field(description="One sentence: which property you are checking and what you will do with it.")
    formula: str | None = Field(
        default=None,
        description="A stoichiometric compound, e.g. 'CsPbI3', 'MAPbI3', 'Cs2AgBiBr6'. Alloys are not database entries: query their end members.",
    )
    elements: list[str] | None = Field(
        default=None, description="Alternative to formula: all entries containing exactly these elements, e.g. ['Cs','Pb','I']."
    )
    database: Literal["auto", "materials_project", "nomad", "aflow"] = Field(
        default="auto", description="'auto' asks every database that is reachable."
    )
    max_results: int = Field(default=5, ge=1, le=10, description="Entries to keep per database.")

    @model_validator(mode="after")
    def _one_selector(self):
        if bool(self.formula) == bool(self.elements):
            raise ValueError("give either formula or elements")
        return self


def _reduce(counts: dict[str, int]) -> dict[str, int]:
    divisor = 0
    for value in counts.values():
        divisor = gcd(divisor, value)
    return {el: v // divisor for el, v in counts.items()}


def parse_plain_formula(text: str) -> dict[str, int]:
    """Integer element counts from a plain database formula such as 'Cs4I12Pb4'."""
    counts: dict[str, int] = {}
    for element, number in re.findall(r"([A-Z][a-z]?)(\d*)", text):
        counts[element] = counts.get(element, 0) + int(number or 1)
    return _reduce(counts)


def pretty(counts: dict[str, int]) -> str:
    """Compact formula, cations before halides (CsPbI3 rather than CsI3Pb)."""
    last = [e for e in ("O", "S", "Se", "F", "Cl", "Br", "I") if e in counts]
    order = [e for e in sorted(counts) if e not in last and e not in ("C", "H", "N")]
    organics = [e for e in ("C", "H", "N") if e in counts]
    return "".join(f"{e}{counts[e] if counts[e] != 1 else ''}" for e in organics + order + last)


def query_aflow(http: HttpClient, counts: dict[str, int] | None, elements: list[str], limit: int) -> list[EvidenceItem]:
    species = ",".join(sorted(elements))
    url = (
        f"{AFLOW_URL}?species({species}),nspecies({len(elements)}),Egap,Egap_type,spacegroup_relax,"
        f"enthalpy_formation_atom,catalog,paging(1,60),format(json)"
    )
    data = http.get_json(url)
    entries = list(data.values()) if isinstance(data, dict) else list(data)
    items = []
    for entry in entries:
        formula = parse_plain_formula(entry.get("compound", ""))
        if counts and formula != counts:
            continue
        items.append(
            EvidenceItem(
                source="aflow",
                item_id=entry.get("auid"),
                title=pretty(formula),
                url=("http://" + entry["aurl"].replace(":", "/", 1)) if entry.get("aurl") else None,
                data={
                    "database": "aflow",
                    "formula": pretty(formula),
                    "space_group": entry.get("spacegroup_relax"),
                    "band_gap_eV": entry.get("Egap"),
                    "band_gap_type": entry.get("Egap_type"),
                    "method": "DFT PBE (AFLOW standard)",
                    "formation_enthalpy_eV_atom": entry.get("enthalpy_formation_atom"),
                    "catalog": entry.get("catalog"),
                },
            )
        )
    # entries that actually carry a band gap first
    items.sort(key=lambda i: i.data["band_gap_eV"] is None)
    return items[:limit]


def query_nomad(http: HttpClient, counts: dict[str, int] | None, elements: list[str], limit: int) -> tuple[list[EvidenceItem], int]:
    query: dict = {"results.properties.electronic.band_gap.value": {"gte": 1e-22}}
    if counts:
        query["results.material.chemical_formula_reduced"] = hill_formula(counts)
    else:
        query["results.material.elements:all"] = sorted(elements)
        query["results.material.n_elements"] = len(elements)
    body = {
        "query": query,
        "pagination": {"page_size": limit, "order_by": "upload_create_time", "order": "desc"},
        "required": {
            "include": [
                "entry_id",
                "results.material.chemical_formula_reduced",
                "results.material.symmetry.space_group_number",
                "results.method.simulation.dft.xc_functional_names",
                "results.method.simulation.program_name",
                "results.properties.electronic.band_gap.value",
            ]
        },
    }
    data = http.post_json(NOMAD_URL, body)
    items = []
    for entry in data.get("data") or []:
        results = entry.get("results", {})
        gaps = [g["value"] / JOULE_PER_EV for g in results.get("properties", {}).get("electronic", {}).get("band_gap", []) if g.get("value") is not None]
        simulation = results.get("method", {}).get("simulation", {})
        formula = results.get("material", {}).get("chemical_formula_reduced")
        items.append(
            EvidenceItem(
                source="nomad",
                item_id=entry.get("entry_id"),
                title=pretty(parse_plain_formula(formula)) if formula else None,
                url=f"https://nomad-lab.eu/prod/v1/gui/entry/id/{entry.get('entry_id')}",
                data={
                    "database": "nomad",
                    "formula": pretty(parse_plain_formula(formula)) if formula else None,
                    "space_group": results.get("material", {}).get("symmetry", {}).get("space_group_number"),
                    "band_gap_eV": round(min(gaps), 4) if gaps else None,
                    "method": "DFT " + "+".join(simulation.get("dft", {}).get("xc_functional_names", []) or ["?"]),
                    "program": simulation.get("program_name"),
                },
            )
        )
    return items, int(data.get("pagination", {}).get("total", len(items)))


def query_materials_project(http: HttpClient, counts: dict[str, int] | None, elements: list[str], limit: int) -> list[EvidenceItem]:
    key = os.environ.get("MP_API_KEY")
    if not key:
        raise HttpError("no API key: set MP_API_KEY to query the Materials Project")
    params = {
        "_fields": "material_id,formula_pretty,band_gap,is_gap_direct,energy_above_hull,formation_energy_per_atom,symmetry,is_stable,theoretical",
        "_limit": limit,
    }
    if counts:
        params["formula"] = pretty(counts)
    else:
        params["chemsys"] = "-".join(sorted(elements))
    data = http.get_json(MP_URL, params=params, headers={"X-API-KEY": key})
    items = []
    for doc in data.get("data") or []:
        items.append(
            EvidenceItem(
                source="materials_project",
                item_id=doc.get("material_id"),
                title=doc.get("formula_pretty"),
                url=f"https://materialsproject.org/materials/{doc.get('material_id')}",
                data={
                    "database": "materials_project",
                    "formula": doc.get("formula_pretty"),
                    "space_group": (doc.get("symmetry") or {}).get("number"),
                    "band_gap_eV": doc.get("band_gap"),
                    "band_gap_type": "direct" if doc.get("is_gap_direct") else "indirect",
                    "method": "DFT (Materials Project workflow)",
                    "energy_above_hull_eV_atom": doc.get("energy_above_hull"),
                    "formation_energy_eV_atom": doc.get("formation_energy_per_atom"),
                    "is_stable": doc.get("is_stable"),
                    "theoretical": doc.get("theoretical"),
                },
            )
        )
    return items


def query_materials_database(args: QueryMaterialsDatabaseArgs, ctx: ToolContext, evidence_id: str) -> ToolOutcome:
    counts: dict[str, int] | None = None
    if args.formula:
        try:
            counts = reduced_integer_formula(args.formula)
        except CompositionError as exc:
            return ToolOutcome(tool="query_materials_database", ok=False, error=f"cannot read formula: {exc}")
        if counts is None:
            return ToolOutcome(
                tool="query_materials_database", ok=False,
                error="This is a fractional (alloy) composition. Databases index stoichiometric compounds: "
                      "query the end members (for example CsPbI3, CsPbBr3, FAPbI3) or pass the element list.",
            )
        elements = sorted(counts)
    else:
        elements = sorted({e.strip() for e in args.elements or []})
    names = ["materials_project", "nomad", "aflow"] if args.database == "auto" else [args.database]
    items: list[EvidenceItem] = []
    ok: list[str] = []
    failed: dict[str, str] = {}
    totals: dict[str, int] = {}
    for name in names:
        try:
            if name == "aflow":
                found = query_aflow(ctx.http, counts, elements, args.max_results)
            elif name == "nomad":
                found, totals["nomad"] = query_nomad(ctx.http, counts, elements, args.max_results)
            else:
                found = query_materials_project(ctx.http, counts, elements, args.max_results)
            items += found
            ok.append(name)
            totals.setdefault(name, len(found))
        except (HttpError, ValueError, KeyError, TypeError) as exc:
            failed[name] = str(exc)[:160]
    record = EvidenceRecord(
        evidence_id=evidence_id, kind="materials_database",
        query={"formula": pretty(counts) if counts else None, "elements": elements, "database": args.database},
        sources_ok=ok, sources_failed=failed, items=items,
    )
    gaps = [i.data["band_gap_eV"] for i in items if i.data.get("band_gap_eV") is not None]
    summary = {
        "evidence_id": evidence_id,
        "queried": {"formula": pretty(counts) if counts else None, "elements": elements},
        "sources_ok": ok,
        "sources_failed": failed,
        "already_known": bool(items),
        "entries_matching_per_database": totals,
        "band_gap_range_eV": [min(gaps), max(gaps)] if gaps else None,
        "entries": [{"id": i.item_id, **{k: v for k, v in i.data.items() if v is not None}} for i in items],
        "note": DFT_NOTE,
    }
    success = bool(ok)
    return ToolOutcome(
        tool="query_materials_database", ok=success, summary=summary,
        error=None if success else "no database could be reached: " + "; ".join(f"{k}: {v}" for k, v in failed.items()),
        evidence=record if success else None,
    )

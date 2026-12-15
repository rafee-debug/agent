"""Connect a published device dataset to the existing catalog and two solver adapters."""
import json
import math
import re
from dataclasses import replace
from pathlib import Path

from device_simulator.helioloop_device import Project

from .references import DOI, consistent


def validate_record(record, *, variant=False):
    """A paper's four summary numbers alone cannot identify a drift-diffusion project."""
    if record["format"] != "pv-device-v1" or not DOI.fullmatch(record["reference_doi"]):
        raise ValueError("Missing publication DOI or unsupported device dataset")
    if (not record["title"].strip() or not record["composition"].strip()
            or not re.fullmatch(r"(?:[A-Z][a-z]?[0-9]*)+", record["hill_formula"])):
        raise ValueError("Missing title, composition or Hill formula")
    if (record["spectrum"] != "AM1.5G" or record["incident_W_m2"] != 1000
            or type(record["device_bias_sign"]) is not int or record["device_bias_sign"] not in (-1, 1)):
        raise ValueError("Unsupported illumination or terminal convention")
    project = Project.from_dict(record["project"])
    if ("series" not in record["project"] or project.temperature != 300
            or len(project.layers)*project.cells_per_layer > 5000
            or project.max_iterations > 1000 or sum(map(len, project.mesh_fractions)) > 5000
            or (project.generation_profile and project.profile_incident_power != 0.1)):
        raise ValueError("Unsupported project settings")
    params = record["two_diode_SI"]
    for key in ("n1", "n2", "R_shunt", "jsc", "j01", "j02"):
        if type(params[key]) not in (float, int) or not math.isfinite(params[key]) or params[key] <= 0:
            raise ValueError("Invalid independent two-diode parameter")
    if "published" in record and not consistent(record["published"]):
        raise ValueError("Inconsistent published metrics at one sun")
    if variant:
        return project.series
    designs = record.get("designs", [])
    if not isinstance(designs, list) or len(designs) > 64:
        raise ValueError("Supply at most 64 complete design records")
    for item in designs:
        if not isinstance(item.get("citation"), str) or not item["citation"].strip():
            raise ValueError("Supply a parameter citation for every alternative design")
        validate_record(item, variant=True)
    variants = record["series_resistances_ohm_cm2"]
    if (not isinstance(variants, list) or not (variants or designs) or any(
            type(r) not in (int, float) or not math.isfinite(r) or r < 0 or r == project.series for r in variants)
            or len(set(variants)) != len(variants)):
        raise ValueError("Supply distinct series-resistance variants")
    return project.series


def bind_device(protocol, record, project_path, metrics):
    """Build the same case-indexed projection as a preregistered study."""
    reference = validate_record(record)
    case = {k: record[k] for k in ("composition", "hill_formula", "device_bias_sign")}
    case["two_diode_SI"] = {k: record["two_diode_SI"][k] for k in ("n1", "n2", "R_shunt", "jsc", "j01", "j02")}
    case["staged_project"] = str(project_path)
    cases = {"reference": {**case, "rs_ohm_cm2": reference}}
    for i, rs in enumerate(record["series_resistances_ohm_cm2"], 1):
        cases[f"design-{i}"] = {**case, "rs_ohm_cm2": rs}
    for i, item in enumerate(record.get("designs", []), 1):
        path = project_path.with_name(f"alternative-{i}.json")
        if json.loads(path.read_bytes()) != item["project"]:
            raise ValueError("Alternative project differs from the approved device")
        cases[f"alternative-{i}"] = {**{k: item[k] for k in ("hill_formula", "composition", "device_bias_sign",
                                                          "two_diode_SI", "citation", "reference_doi")},
                                    "rs_ohm_cm2": item["project"]["series"], "staged_project": str(path)}
    scope = "Screening of the explicitly reviewed single-junction designs."
    return {**protocol, "purpose": scope, "scope": scope, "composition": record["composition"],
            "hill_formula": record["hill_formula"], "published": metrics,
            "baseline_source_doi": record["reference_doi"], "reference_id": "reference",
            "reference_rs_ohm_cm2": reference, "catalog": cases}


def check_inputs_used(row, path, case):
    """Compare the actual archived solver settings to the reviewed case during replay."""
    if row["tool"] == "solcore":
        params = row["output"]["parameters"]
        if any(params.get(k) != v for k, v in case["two_diode_SI"].items()):
            raise ValueError("Solcore parameters differ from the reviewed device")
    elif row["tool"] == "helioloop_device":
        project = Project.from_dict(json.loads(Path(case["staged_project"]).read_bytes()))
        actual = Project.from_dict(json.loads(path.with_name("project.json").read_bytes()))
        if (replace(project, series=case["rs_ohm_cm2"]) != actual
                or row["output"]["bias_sign"] != case["device_bias_sign"]):
            raise ValueError("Solver project differs from the reviewed device")

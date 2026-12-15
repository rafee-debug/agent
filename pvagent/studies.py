"""Load a separately preregistered screening study and archive its immutable inputs."""
import hashlib
import json
import math
import re
from pathlib import Path

from .physics import LOCK, digest


def load_study(journal, path=None, expected=None):
    saved = journal.root / "inputs" / "study.json"
    if (path or saved.exists()) and journal.latest("topic")[0]:
        raise ValueError("Topic runs cannot be replaced by a study")
    original = Path(path).resolve() if path else saved
    if not path and not saved.exists():
        return json.loads(LOCK.read_bytes())
    if path and not expected:
        raise ValueError("Provide --study-sha256 for the preregistered study JSON")
    blob = original.read_bytes()
    identity = hashlib.sha256(blob).hexdigest()
    if expected and identity != expected.lower():
        raise ValueError("Study SHA-256 differs from the preregistration")
    if saved.exists() and saved.read_bytes() != blob:
        raise ValueError("This run directory belongs to a different study")
    existing = [p for _,_,k,p,*_ in journal.events() if k == "campaign"]
    if existing and existing[0].get("study_sha256") != identity:
        raise ValueError("An existing campaign cannot change study")
    spec = json.loads(blob)
    if spec["format"] != "pv-study-v1" or len(spec["cases"]) < 2:
        raise ValueError("A study needs a published reference and at least one design")
    if spec["spectrum"] != "AM1.5G" or spec["temperature_K"] != 300 or spec["incident_W_m2"] != 1000:
        raise ValueError("The calibrated device adapter supports one sun AM1.5G and 300 K")
    if not 0 < spec["target_pct"] < 100:
        raise ValueError("Invalid preregistered efficiency target")
    protocol = json.loads(LOCK.read_bytes())
    cases, evidence = {}, []
    saved.parent.mkdir(exist_ok=True)
    for case in spec["cases"]:
        if "staged_project" in case:
            raise ValueError("staged_project is reserved for a verified native project")
        name = case["id"]
        if name in cases or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,55}", name):
            raise ValueError("Invalid or repeated design identifier")
        if not re.fullmatch(r"(?:[A-Z][a-z]?[0-9]*)+", case["hill_formula"]):
            raise ValueError("Supply a reduced integer Hill formula")
        if not all(str(case[k]).strip() for k in ("composition", "parameter_source", "deck_source")):
            raise ValueError("Each design needs materials and parameter provenance")
        if not math.isfinite(case["rs_ohm_cm2"]) or case["rs_ohm_cm2"] < 0:
            raise ValueError("Invalid series resistance")
        params = case["two_diode_SI"]
        for k in ("n1", "n2", "jsc", "R_shunt", "j01", "j02"):
            if not math.isfinite(params[k]) or params[k] < 0:
                raise ValueError(f"Invalid equivalent-circuit parameter {k}")
        if min(params["n1"], params["n2"], params["R_shunt"], params["jsc"]) <= 0 or params["j01"]+params["j02"] <= 0:
            raise ValueError("Invalid current-voltage model")
        hashed = case["deck_sha256"]
        if not re.fullmatch(r"[a-f0-9]{64}", hashed):
            raise ValueError("Invalid deck hash")
        dest = saved.parent / (hashed+".scaps")
        source = (original.parent/case["deck"]).resolve() if path else dest
        if path and not source.is_relative_to(original.parent):
            raise ValueError("Place the source decks inside the study directory")
        if digest(source) != hashed:
            raise ValueError(f"Deck hash mismatch for {name}")
        if not dest.exists():
            dest.write_bytes(source.read_bytes())
        if digest(dest) != hashed:
            raise ValueError("Archived input deck changed")
        cases[name] = {**case, "staged_deck": str(dest)}
        evidence.append(dest)
        if "device_project" in case:
            project_hash = case["device_project_sha256"]
            if not re.fullmatch(r"[a-f0-9]{64}", project_hash) or type(case.get("device_bias_sign")) is not int or case["device_bias_sign"] not in (-1, 1):
                raise ValueError("Supply a device project digest and terminal bias sign")
            archived = saved.parent / (project_hash + ".json")
            project = (original.parent / case["device_project"]).resolve() if path else archived
            if not project.is_relative_to(original.parent) or digest(project) != project_hash:
                raise ValueError("Invalid native project path or hash")
            if not archived.exists():
                archived.write_bytes(project.read_bytes())
            if digest(archived) != project_hash:
                raise ValueError("Archived device project changed")
            cases[name]["staged_project"] = str(archived)
            evidence.append(archived)
    reference = cases[spec["reference_id"]]
    metrics = spec["published"]
    if set(metrics) != set(protocol["absolute_tolerances"]) or not all(
            math.isfinite(v) and v > 0 for v in metrics.values()):
        raise ValueError("All four positive published reference metrics are required")
    if not saved.exists():
        saved.write_bytes(blob)
        journal.log("study_lock", {"sha256": identity, "files": journal.hashes([saved, *evidence])})
    return {**protocol, "catalog": cases, "study_sha256": identity, "scope": spec["scope"],
            "purpose": spec["scope"], "source_doi": spec["reference_doi"],
            "published": metrics, "reference_id": reference["id"],
            "reference_rs_ohm_cm2": reference["rs_ohm_cm2"], "hill_formula": reference["hill_formula"],
            "target": {**protocol["target"], "value": spec["target_pct"]}}


def catalog_actions(results, protocol, verdict):
    from .agent import call, key
    done = {key(r) for r in results}
    checked = {r["args"]["formula"] for r in results if r["tool"] == "materials"}
    reference = protocol["reference_id"]
    ref = protocol["catalog"][reference]
    menu = [call("literature", provider="semantic_scholar", query="DOI:"+protocol["source_doi"]),
            call("literature", provider="arxiv", query=ref["composition"]+" solar cell"),
            call("web", query=ref["composition"]+" photovoltaic device parameters")]
    cases = protocol["catalog"] if verdict["reference_validated"] else {reference: ref}
    for name, case in cases.items():
        formula = case["hill_formula"]
        if formula not in checked:
            menu.append(call("materials", formula=formula))
            continue
        args = {"case": name, "rs": case["rs_ohm_cm2"]}
        menu.append(call("solcore", **args))
        sim = next((r for r in results if r["tool"] == "solcore" and r["args"] == args), None)
        cross = call("helioloop_device", **args)
        if name == reference:
            if verdict["reproduction"]["solcore"]["passed"]:
                menu.append(cross)
        elif sim and sim["output"]["metrics"]["pce_pct"] >= verdict["target_pct"] and key(cross) not in done:
            return [cross]
    return list({key(a): a for a in menu if key(a) not in done}.values())


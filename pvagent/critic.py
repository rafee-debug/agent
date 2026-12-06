"""Pure numerical decisions. Status is derived from evidence at the same resistance."""
import math


def difference(metrics, reference, protocol):
    delta = {k: abs(metrics[k] - reference[k]) for k in protocol["absolute_tolerances"]}
    passed = all(math.isfinite(v) and v <= protocol["absolute_tolerances"][k] for k,v in delta.items())
    return {"absolute_errors": delta, "passed": passed}


def result_summary(results, protocol):
    baseline = protocol.get("reference_id", protocol["reference_rs_ohm_cm2"])
    target = protocol["target"]["value"]
    cases = {}
    for result in results:
        if result["tool"] in ("solcore", "scaps"):
            key = result["args"].get("case", result["args"]["rs"])
            cases.setdefault(key, {})[result["tool"]] = result["output"]["metrics"]
    base = cases.get(baseline, {})
    reproduction = {k: difference(m, protocol["published"], protocol) for k, m in base.items()}
    validated = len(reproduction) == 2 and all(x["passed"] for x in reproduction.values())
    passed = []
    checks = {}
    for rs, pair in cases.items():
        targets = {k: math.isfinite(m["pce_pct"]) and m["pce_pct"] >= target for k, m in pair.items()}
        check = {"at_or_above_target": targets}
        if len(pair) == 2:
            check["agreement"] = difference(pair["solcore"], pair["scaps"], protocol)
            if rs != baseline and validated and all(targets.values()) and check["agreement"]["passed"]:
                passed.append(rs)
        checks[str(rs)] = check
    return {"reproduction": reproduction, "reference_validated": validated,
            "checks": checks, "accepted_designs": passed, "target_pct": target}


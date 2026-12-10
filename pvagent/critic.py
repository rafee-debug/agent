"""Pure numerical decisions. Status is derived from evidence at the same resistance."""
import math


def difference(metrics, reference, protocol):
    limits = protocol["absolute_tolerances"]
    delta = {}
    for metric in limits:
        error = abs(metrics[metric] - reference[metric])
        delta[metric] = error if math.isfinite(error) else None
    passed = all(error is not None and error <= limits[metric] for metric, error in delta.items())
    return {"absolute_errors": delta, "passed": passed}


def baseline_check(metrics, protocol):
    if metrics is None:
        return {"status": "missing", "passed": False, "absolute_errors": {}, "failed_metrics": {}}
    reference = protocol["published"]
    check = difference(metrics, reference, protocol)
    failures = {}
    for metric, error in check["absolute_errors"].items():
        limit = protocol["absolute_tolerances"][metric]
        if error is not None and error <= limit:
            continue
        failures[metric] = {
            "observed": metrics[metric] if error is not None else None, "reference": reference[metric],
            "tolerance": limit, "absolute_error": error,
            "excess_over_tolerance": error - limit if error is not None else None,
            "relative_error_pct": 100 * error / abs(reference[metric]) if error is not None and reference[metric] else None,
            "excess_over_tolerance_pct": 100 * (error - limit) / limit if error is not None and limit else None,
        }
    return {**check, "status": "missed" if failures else "passed", "failed_metrics": failures}


def result_summary(results, protocol):
    baseline = protocol.get("reference_id", protocol["reference_rs_ohm_cm2"])
    target = protocol["target"]["value"]
    cases = {}
    for result in results:
        if result["tool"] in ("solcore", "helioloop_device"):
            key = result["args"].get("case", result["args"]["rs"])
            cases.setdefault(key, {})[result["tool"]] = result["output"]["metrics"]
    base = cases.get(baseline, {})
    reproduction = {engine: baseline_check(base.get(engine), protocol) for engine in ("solcore", "helioloop_device")}
    validated = all(x["passed"] for x in reproduction.values())
    passed = []
    checks = {}
    for rs, pair in cases.items():
        targets = {k: math.isfinite(m["pce_pct"]) and m["pce_pct"] >= target for k, m in pair.items()}
        check = {"at_or_above_target": targets}
        if len(pair) == 2:
            check["agreement"] = difference(pair["solcore"], pair["helioloop_device"], protocol)
            if rs != baseline and validated and all(targets.values()) and check["agreement"]["passed"]:
                passed.append(rs)
        checks[str(rs)] = check
    return {"reproduction": reproduction, "reference_validated": validated,
            "checks": checks, "accepted_designs": passed, "target_pct": target}


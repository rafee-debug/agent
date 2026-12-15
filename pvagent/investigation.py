"""Evidence-driven diagnosis. These observations cannot change a scientific gate."""
import math

from .agent import ENGINES, key


def residuals(observed, expected, limits):
    failures = []
    for name, limit in limits.items():
        actual = observed[name]
        reference = expected[name]
        delta = actual - reference
        if abs(delta) <= limit:
            continue
        # A scale signature is a reason to inspect units, never a license to convert the data.
        factors = [factor for factor in (0.001, 0.01, 0.1, 10, 100, 1000)
                   if abs(actual * factor - reference) <= limit]
        failures.append(dict(metric=name, observed=actual, reference=reference, delta=delta, limit=limit,
                             possible_scale_factors=factors))
    return sorted(failures, key=lambda f: abs(f["delta"])/(f["limit"] or 1e-15), reverse=True)


def diagnose_event(protocol, results, failures, kind, event):
    """Derive a bounded next operation from typed failures and measured discrepancies."""
    if kind == "tool_error":
        status = event.get("http_status")
        problem = event.get("error_type", "unknown")
        transient = status in (408, 429, 502, 503, 504) or problem in {
            "ConnectionError", "ReadTimeout", "ConnectTimeout", "Timeout", "TimeoutError"}
        tries = failures.get(key(event), 0)
        return dict(call=event["call"], tool=event["tool"], error_type=problem, http_status=status,
                    previous_failures=tries, next_step="retry_once" if transient and not tries else "exclude_failed_call")
    if kind != "critic" or not results or event["accepted_designs"]:
        return None
    row = results[-1]
    if row["tool"] not in ENGINES:
        return None
    args = row["args"]
    design = args.get("case", args["rs"])
    baseline = design == protocol.get("reference_id", protocol["reference_rs_ohm_cm2"])
    metrics = row["output"]["metrics"]
    other = next((r for r in reversed(results[:-1]) if r["tool"] in ENGINES
                  and r["tool"] != row["tool"] and r["args"] == args), None)
    expected = protocol["published"] if baseline else other["output"]["metrics"] if other else None
    misses = residuals(metrics, expected, protocol["absolute_tolerances"]) if expected else []
    shortfall = protocol["target"]["value"] - metrics["pce_pct"]
    if not misses and (baseline or shortfall <= 0):
        return None
    return dict(call=event["call"], tool=row["tool"], design=design, baseline=baseline,
                comparison="published" if baseline else other["call"] if other else None,
                discrepancies=misses, shortfall_pct_points=None if baseline else shortfall,
                next_step="probe_reference" if baseline else "screen_remaining_locked_options")


def native_checks(protocol, results):
    """Generate checks from the actual failed quantities, across any reviewed native project."""
    from .critic import result_summary
    reproduction = result_summary(results, protocol)["reproduction"]
    checks = {}
    for engine, check in reproduction.items():
        if check["status"] != "missed":
            continue
        item = next(r for r in reversed(results) if r["tool"] == engine
                    and r["args"].get("case") == protocol["reference_id"])
        observations = item["output"]["metrics"]
        for failure in residuals(observations, protocol["published"], protocol["absolute_tolerances"]):
            name = engine + "." + failure["metric"]
            checks[name] = dict(call=item["call"], **failure)
    return checks


def native_probe(check, protocol, results, root):
    """Independently reconstruct the measured quantity and compare projection and units."""
    import numpy as np
    from .device_record import check_inputs_used
    from .physics import operating_points
    probe = native_checks(protocol, results)[check]
    item = next(r for r in results if r.get("call") == probe["call"])
    path = root/item["output"]["curve"]
    case = protocol["catalog"][protocol["reference_id"]]
    check_inputs_used(item, path, case)
    v, j = np.loadtxt(path, delimiter=",", skiprows=1).T
    independent = operating_points(v, j, protocol["incident_W_m2"])
    measured = independent[probe["metric"]]
    if not math.isclose(measured, probe["observed"], abs_tol=1e-9, rel_tol=0):
        raise ValueError("Archived observation does not match the curve")
    reported = protocol["published"]
    product = reported["voc_V"]*reported["jsc_mA_cm2"]*reported["ff_pct"]/100
    return dict(check=check, passed=False, restart_baseline=False,
                observations=[dict(field=check, passed=False, **probe, recomputed=measured,
                                   reported_power_residual_pp=product-reported["pce_pct"])],
                next_step="review_units" if probe["possible_scale_factors"] else "review_reference_and_model")

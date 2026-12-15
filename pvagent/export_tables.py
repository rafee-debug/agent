"""Tabulate journal events and solver samples, retaining the original call IDs."""
import csv
import json
from collections import defaultdict

from .journal import canonical


def device_rows(tables, folder, key, out):
    native = json.loads((folder / "native.json").read_bytes())
    project = json.loads((folder / "project.json").read_bytes())
    sign = out["bias_sign"]
    tables["device_sweeps"].append(dict(
        **key, bias_sign=sign, incident_W_cm2=native["incident_W_cm2"],
        max_current_spread_A_cm2=native.get("max_current_spread_A_cm2"),
        native_metrics_notice=native.get("operating_points_unavailable"),
        photon_bins_sha256=out.get("photon_bins_sha256")))
    for i, (v, j) in enumerate(zip(native["terminal_voltage_V"], native["current_density_A_cm2"], strict=True)):
        tables["device_native_samples"].append(dict(
            **key, sample=i, native_V=v, native_A_cm2=j, voltage_V=sign*v, delivered_mA_cm2=-1000*sign*j))
    for i, (depth, rate) in enumerate(project.get("generation_profile") or []):
        tables["device_generation"].append(dict(**key, sample=i, depth_um=depth, generation_cm3_s=rate))
    for i, layer in enumerate(project["layers"]):
        scalars = {k: v for k, v in layer.items() if k not in ("traps", "absorption_table")}
        tables["device_layers"].append(dict(**key, layer_index=i, **scalars))
        for j, trap in enumerate(layer.get("traps", [])):
            tables["device_bulk_traps"].append(dict(**key, layer_index=i, trap_index=j, **trap))
    for i, sheet in enumerate(project.get("interface_traps", [])):
        tables["device_interfaces"].append(dict(**key, interface_index=i, **sheet))


def comparisons(tables, key, limits, name, engine, ref, observed):
    for metric, limit in limits.items():
        delta = observed[metric] - ref[metric]
        tables["tolerance_checks"].append(dict(
            **key, reference=name, observed=engine, metric=metric, reference_value=ref[metric],
            observed_value=observed[metric], observed_minus_reference=delta, absolute_error=abs(delta),
            absolute_tolerance=limit, passed=abs(delta) <= limit))


def export_tables(root, events, protocol):
    folder = root / "tables"
    folder.mkdir()
    tables = defaultdict(list)
    base = protocol.get("reference_id", protocol["reference_rs_ohm_cm2"])
    target = protocol["target"]["value"]
    limits = protocol["absolute_tolerances"]
    records = {n: (utc, row) for n, utc, _, row, *_ in events}
    critics = {row["call"]: (n, utc, row) for n, utc, kind, row, *_ in events if kind == "critic"}
    solcore = {}

    # Stream the largest table, even if the campaign used the entire grid.
    with (folder / "curves.csv").open("w", encoding="utf-8", newline="") as stream:
        curves = csv.writer(stream, lineterminator="\n")
        curves.writerow(["call", "engine", "rs_ohm_cm2", "case", "sample",
                         "voltage_V", "delivered_mA_cm2", "power_mW_cm2"])
        for n, utc, kind, body, *_ in events:
            if kind in {"discovery_result", "discovery_error"}:
                start, request = records[body["call"]]
                output = body.get("output", {})
                tables["source_searches"].append(dict(
                    call=body["call"], result_event=n, started_utc=start, finished_utc=utc,
                    tool=request["tool"], arguments_json=canonical(request["args"]),
                    provider=output.get("provider"), error=body.get("error_type")))
            if kind == "protocol_proposal":
                for i, paper in enumerate(body["candidates"]):
                    tables["references"].append(dict(
                        proposal_event=n, choice=i, source_event=paper["source_event"],
                        doi=paper["doi"], title=paper["title"],
                        model=paper["model"], runnable=paper["runnable"], **paper["published"]))
            if kind == "http_response":
                request = records[body["request"]][1]
                for path, sha in body["files"].items():
                    tables["http_exchanges"].append(dict(
                        request_event=body["request"], response_event=n, utc=utc, method=request["method"],
                        url=request["url"], status=body["status"], content_type=body["content_type"],
                        body_path=path, body_sha256=sha))
            if kind == "decision":
                for option, action in body["menu"].items():
                    tables["planner_options"].append(dict(
                        decision_event=n, utc=utc, model=body["model"], option=option,
                        selected=option == body["selected"], tool=action["tool"],
                        rs_ohm_cm2=action["args"].get("rs"), arguments_json=canonical(action["args"]),
                        **({"agent": body["agent"]} if "agent" in body else {})))
            if kind == "query_format":
                tables["query_formats"].append(dict(event=n, utc=utc, agent=body["agent"],
                    tool=body["action"]["tool"], selected=body["selected"], query=body["query"]))
            if kind == "diagnostic" and body["restart_baseline"]:
                solcore.clear()
            if kind not in {"tool_result", "tool_error"}:
                continue
            call, engine, args = body["call"], body["tool"], body["args"]
            out = body.get("output", {})
            tables["calls"].append(dict(
                call=call, result_event=n, started_utc=records[call][0], finished_utc=utc,
                tool=engine, arguments_json=canonical(args), curve=out.get("curve"),
                result_files=len(body["files"]), error=body.get("error")))
            if engine == "materials":
                for item in out.get("entries", []):
                    tables["nomad_entries"].append(dict(
                        call=call, provider=out["provider"], formula=out["formula"], entry_id=item["entry_id"],
                        reported_band_gaps_eV_json=canonical(item["reported_band_gaps_eV"]),
                        reported_device_json=canonical(item["reported_device"])))
            if kind == "tool_error" or engine not in {"solcore", "helioloop_device"}:
                continue
            rs, case = args["rs"], args.get("case")
            design = args.get("case", rs)
            key = dict(call=call, rs_ohm_cm2=rs, case=case)
            path = root / out["curve"]
            samples = 0
            with path.open(encoding="utf-8", newline="") as raw:
                for row in csv.DictReader(raw):
                    v, j = float(row["voltage_V"]), float(row["delivered_mA_cm2"])
                    curves.writerow([call, engine, rs, case, samples, v, j, v*j])
                    samples += 1
            metrics = out["metrics"]
            if call not in critics:
                raise ValueError(f"Missing critic event for call {call}")
            event, time, verdict = critics[call]
            check = verdict["checks"][str(design)]
            targets = check["at_or_above_target"]
            tables["measurements"].append(dict(
                **key, engine=engine, role="reference" if design == base else "screening",
                **metrics, margin_pp=metrics["pce_pct"]-target, meets_target=targets[engine],
                accepted_after_call=design in verdict["accepted_designs"],
                critic_event=event, samples=samples, curve=out["curve"]))
            tables["critic_events"].append(dict(
                **key, critic_event=event, utc=time, engine=engine,
                reference_validated=verdict["reference_validated"],
                solcore_target_met=targets.get("solcore"), device_target_met=targets.get("helioloop_device"),
                agreement=check.get("agreement", {}).get("passed"),
                accepted_designs_json=canonical(verdict["accepted_designs"])))
            if design == base:
                comparisons(tables, key, limits, "published", engine, protocol["published"], metrics)
            if engine == "solcore":
                solcore[design] = metrics
                tables["solcore_parameters"].append({**key, **out["parameters"]})
            else:
                comparisons(tables, key, limits, "solcore", engine, solcore[design], metrics)
                device_rows(tables, path.parent, key, out)

    for name, rows in tables.items():
        with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            fields = dict.fromkeys(k for row in rows for k in row)
            writer = csv.DictWriter(stream, fieldnames=list(fields), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    return tables["measurements"]

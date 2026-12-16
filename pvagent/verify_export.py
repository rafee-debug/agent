"""Offline audit of an extracted pvagent bundle. Requires only the Python standard library."""
import csv
import hashlib
import json
import math
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUN = ROOT / "evidence"
ENGINES = ("solcore", "helioloop_device")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def check_files():
    inventory = {}
    for line in (ROOT / "SHA256SUMS").read_text("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        path = ROOT / name
        require(path.resolve().is_relative_to(ROOT) and name not in inventory, name)
        require(sha(path) == digest, f"Checksum mismatch: {name}")
        inventory[name] = digest
    files = {p.relative_to(ROOT).as_posix() for p in ROOT.rglob("*")
             if p.is_file() and "__pycache__" not in p.parts and p.name != ".run.lock"}
    require(files == set(inventory) | {"SHA256SUMS"}, "Incomplete file inventory")
    return inventory


def check_journal(inventory):
    with closing(sqlite3.connect((RUN / "journal.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        events = db.execute("SELECT n,utc,kind,payload,prior,sha FROM events ORDER BY n").fetchall()
    lines = (RUN / "events.jsonl").read_text("utf-8").splitlines()
    prior = "0"*64
    decoded = []
    for index, (event, line) in enumerate(zip(events, lines, strict=True), 1):
        n, utc, kind, body, prev, digest = event
        row = json.loads(body)
        payload = json.dumps([n, utc, kind, row, prev], sort_keys=True, separators=(",", ":"), allow_nan=False)
        require(n == index and prev == prior and hashlib.sha256(payload.encode()).hexdigest() == digest,
                f"Journal chain at event {n}")
        require(json.loads(line) == dict(n=n, utc=utc, kind=kind, payload=row, prior=prev, sha=digest),
                f"Journal export at event {n}")
        for name, expected in row.get("files", {}).items():
            require(inventory["evidence/" + name] == expected, f"Evidence at event {n}: {name}")
        if kind == "manifest":
            for name, expected in row["inputs"].items():
                actual = inventory[name]
                if name.startswith("device_simulator/"):
                    actual = hashlib.sha256((ROOT / name).read_text("utf-8").encode()).hexdigest()
                require(actual == expected, f"Manifest input: {name}")
        decoded.append((n, kind, row))
        prior = digest
    return decoded, prior


def policy(events):
    lock = ROOT / "protocol/benchmark-device-v1.json"
    p = read(lock)
    base = p["reference_rs_ohm_cm2"]
    target = p["target"]["value"]
    locks = {"study_sha256": None, "next_protocol_sha256": None}
    for key, filename in [("study_sha256", "study.json"), ("next_protocol_sha256", "next-protocol.json")]:
        path = RUN / "inputs" / filename
        if path.exists():
            locks[key] = sha(path)
            settings = read(path)
            target = settings["target_pct"]
            p["source_doi"] = settings.get("reference_doi", settings.get("source_doi"))
            if key == "study_sha256":
                base = settings["reference_id"]
                p["published"] = settings["published"]
                p["catalog"] = {case["id"]: case for case in settings["cases"]}
            else:
                p["absolute_tolerances"] = settings["absolute_tolerances"]
    topics = [row for _, kind, row in events if kind == "topic"]
    if topics:
        (topic,) = topics
        proposal_n, proposal = [(n, r) for n, k, r in events if k == "protocol_proposal"][-1]
        (approval_n, review_kind, approval), = [
            (n, k, r) for n, k, r in events if k in {"human_confirmation", "agent_review"}
        ]
        (lock_n,) = [n for n, k, _ in events if k == "next_protocol_lock"]
        db_lines = (RUN / "events.jsonl").read_text("utf-8").splitlines()
        require(approval["approved"] is True and lock_n == approval_n + 1 == proposal_n + 2
                and approval["proposal_sha256"] == json.loads(db_lines[proposal_n-1])["sha"]
                and proposal["topic"] == topic["question"]
                and all(n > lock_n for n, k, _ in events if k in {"campaign", "manifest", "critic", "tool_call"})
                and approval["draft"] == read(RUN / "inputs/next-protocol.json"), "Recorded protocol review")
        require(type(approval["choice"]) is int and 0 <= approval["choice"] < len(proposal["candidates"]),
                "Invalid reviewed choice")
        choice = proposal["candidates"][approval["choice"]]
        goal = topic.get("mission")
        if goal:
            require(review_kind == "agent_review" and goal["policy"] == "helioloop-evidence-v1"
                    and goal["target_pct"] == target, "Autonomous mission target and policy")
            observed = set()
            for _, kind, row in events[:proposal_n-1]:
                if kind != "discovery_result":
                    continue
                for paper in row["output"].get("papers", []):
                    ids = paper.get("externalIds") if isinstance(paper, dict) else None
                    if isinstance(ids, dict) and isinstance(ids.get("DOI"), str):
                        observed.add(ids["DOI"].casefold())
            eligible = next((i for i, item in enumerate(proposal["candidates"])
                             if item["runnable"] and item["doi"].casefold() in observed
                             and (goal["reference_doi"] is None or item["doi"].casefold() == goal["reference_doi"])
                             and target > item["published"]["pce_pct"]), None)
            require(eligible == approval["choice"], "Automatic reference selection")
            require(all((r["endpoint"], r["model"]) == ("local:evidence-policy", goal["policy"])
                        for _, kind, r in events if kind == "campaign"), "Autonomous campaign policy")
            require(all(r["model"] == goal["policy"] and r["selected"] == "A1"
                        for _, kind, r in events if kind == "decision"), "Autonomous action policy")
        else:
            require(review_kind == "human_confirmation", "Operator protocol approval")
        require(choice["source_event"] == approval["source_event"] and target > choice["published"]["pce_pct"],
                "Invalid reviewed source or target")
        original = read(lock)
        require(choice["runnable"] and choice["doi"] == p["source_doi"]
                and all(limit <= original["absolute_tolerances"][k]
                        for k, limit in p["absolute_tolerances"].items()), "Reviewed design")
        if choice["model"] == "native":
            output = events[approval["source_event"]-1][2]["output"]
            data = output["devices"][choice["record"]]["record"]
            require(data["reference_doi"] == choice["doi"]
                    and data["project"] == read(RUN / "inputs/reviewed-project.json"), "Native dataset")
            p["published"] = choice["published"]
            base = "reference"
            series = [data["project"]["series"], *data["series_resistances_ohm_cm2"]]
            p["catalog"] = {f"design-{i}" if i else base:
                            dict(rs_ohm_cm2=rs, device_project=True, device_bias_sign=data["device_bias_sign"])
                            for i, rs in enumerate(series)}
            for i, alt in enumerate(data.get("designs", []), 1):
                require(alt["project"] == read(RUN / f"inputs/alternative-{i}.json"), "Alternative dataset")
                p["catalog"][f"alternative-{i}"] = dict(rs_ohm_cm2=alt["project"]["series"], device_project=True,
                                                        device_bias_sign=alt["device_bias_sign"])
        else:
            require(choice["doi"] == original["source_doi"] and choice["published"] == original["published"],
                    "Bundled reference")
    campaigns = [row for _, kind, row in events if kind == "campaign"]
    require(campaigns and not all(locks.values()), "Invalid campaign locks")
    for campaign in campaigns:
        require(campaign["protocol_hash"] == sha(lock)
                and all(campaign.get(k) == v for k, v in locks.items()), "Protocol hash")
    return p, base, target


def points(samples, irradiance):
    """Independent interpolation and sampled maximum, with the first maximum winning ties."""
    require(len(samples) >= 10 and all(math.isfinite(v) and math.isfinite(j) for v, j in samples),
            "Invalid curve")
    pairs = list(zip(samples, samples[1:]))
    require(all(a[0] < b[0] for a, b in pairs), "Unordered voltage")
    (jsc,) = [j - v*((k-j)/(w-v)) for (v, j), (w, k) in pairs if v <= 0 < w]
    (voc,) = [v + j*(w-v)/(j-k) for (v, j), (w, k) in pairs if w > 0 and j > 0 >= k]
    vm, jm = max(((v, j) for v, j in samples if v >= 0 and j >= 0), key=lambda pair: pair[0]*pair[1])
    power = vm*jm
    return dict(voc_V=voc, jsc_mA_cm2=jsc, ff_pct=100*power/(voc*jsc),
                pce_pct=1000*power/irradiance, vmpp_V=vm, jmpp_mA_cm2=jm)


def check_curve(row, p, combined, native_samples, summary):
    call, engine, args, out = row["call"], row["tool"], row["args"], row["output"]
    path = RUN / out["curve"]
    key = (call, engine, args["rs"], args.get("case", ""))

    def identity(item):
        return int(item["call"]), item["engine"], float(item["rs_ohm_cm2"]), item["case"]

    require(out["curve"] in row["files"] and identity(summary) == key and summary["curve"] == out["curve"],
            f"Measurement at call {call}")
    samples = [(float(r["voltage_V"]), float(r["delivered_mA_cm2"])) for r in rows(path)]
    require(int(summary["samples"]) == len(samples), f"Sample count at call {call}")
    for i, (v, j) in enumerate(samples):
        item = next(combined)
        require(identity(item) == key and int(item["sample"]) == i and
                (float(item["voltage_V"]), float(item["delivered_mA_cm2"]), float(item["power_mW_cm2"]))
                == (v, j, v*j), f"Curve at call {call}, sample {i}")
    if engine == "helioloop_device":
        native = read(path.with_name("native.json"))
        project = read(path.with_name("project.json"))
        case = p.get("catalog", {}).get(args.get("case"), {})
        sign = case["device_bias_sign"] if "device_project" in case else -1
        require(out["bias_sign"] == sign and samples == [(sign*v, -1000*sign*j) for v, j in
                zip(native["terminal_voltage_V"], native["current_density_A_cm2"], strict=True)],
                f"Native polarity or units at call {call}")
        for i, (v, j) in enumerate(samples):
            item = next(native_samples)
            require(int(item["call"]) == call and int(item["sample"]) == i
                    and float(item["native_V"]) == native["terminal_voltage_V"][i]
                    and float(item["native_A_cm2"]) == native["current_density_A_cm2"][i]
                    and (float(item["voltage_V"]), float(item["delivered_mA_cm2"])) == (v, j),
                    f"Native table at call {call}, sample {i}")
        require(project["series"] == args["rs"] and project["temperature"] == p["temperature_K"]
                and math.isclose(native["incident_W_cm2"]*1e4, p["incident_W_m2"], rel_tol=1e-6),
                f"Device conditions at call {call}")
    measured = points(samples, p["incident_W_m2"])
    for k, value in measured.items():
        require(abs(out["metrics"][k] - value) <= 1e-9 and float(summary[k]) == out["metrics"][k],
                f"Metric {k} at call {call}")
    return measured, len(samples)


def audit(events, result, p, base, target):
    limits = p["absolute_tolerances"]

    def agree(a, b):
        return all(abs(a[k]-b[k]) <= limit for k, limit in limits.items())

    calls, cases, active, accepted = {}, {}, [], []
    measurements = rows(RUN / "tables/measurements.csv")
    combined = rows(RUN / "tables/curves.csv")
    native_samples = rows(RUN / "tables/device_native_samples.csv")
    gates = rows(RUN / "tables/critic_events.csv")
    count = samples = 0
    pending = None
    for n, kind, row in events:
        if kind == "tool_call":
            calls[n] = row
        if kind == "diagnostic" and row["restart_baseline"]:
            cases.clear()
            active.clear()
            accepted.clear()
        if kind == "tool_result" and row["tool"] in ENGINES:
            engine, args, call = row["tool"], row["args"], row["call"]
            require(not accepted and pending is None and calls[call] == dict(tool=engine, args=args),
                    f"Unexpected call {call}")
            design = args.get("case", args["rs"])
            if "catalog" in p:
                require(p["catalog"][design]["rs_ohm_cm2"] == args["rs"], f"Catalog case {design}")
            else:
                rs = args["rs"]
                require("case" not in args and 0.20 <= rs <= base and round(rs, 2) == rs, f"Grid {rs}")
            summary = next(measurements)
            metrics, size = check_curve(row, p, combined, native_samples, summary)
            count += 1
            samples += size
            pair = cases.setdefault(design, {})
            require(engine not in pair, f"Repeated engine at call {call}")
            if engine == "helioloop_device":
                sol = pair["solcore"]
                require(agree(sol, p["published"]) if design == base else sol["pce_pct"] >= target,
                        f"Premature device cross-check at call {call}")
            pair[engine] = metrics
            baseline = cases.get(base, {})
            reproduced = {e: e in baseline and agree(baseline[e], p["published"]) for e in ENGINES}
            ready = all(reproduced.values())
            require(design == base or ready, "Screening before reproduction")
            meets = {name: m["pce_pct"] >= target for name, m in pair.items()}
            agreement = len(pair) == 2 and agree(pair["solcore"], pair["helioloop_device"])
            if design != base and ready and agreement and all(meets.values()):
                accepted.append(design)
            out = row["output"]
            active.append(dict(engine=engine, **args, **out["metrics"], curve=out["curve"]))
            pending = call
        if kind == "critic":
            require(pending is not None and row["call"] == pending, f"Critic order at event {n}")
            gate = next(gates)
            check = row["checks"][str(design)]
            require(all(row["reproduction"][e]["passed"] == reproduced[e] for e in ENGINES)
                    and gate["engine"] == engine and gate["reference_validated"] == str(ready)
                    and gate["solcore_target_met"] == str(meets["solcore"])
                    and gate["device_target_met"] == str(meets.get("helioloop_device", ""))
                    and gate["agreement"] == (str(agreement) if len(pair) == 2 else ""),
                    f"Reproduction or gate table at event {n}")
            require(int(summary["critic_event"]) == int(gate["critic_event"]) == n
                    and int(gate["call"]) == pending and row["target_pct"] == target
                    and row["reference_validated"] == ready and check["at_or_above_target"] == meets
                    and check.get("agreement", {}).get("passed", False) == agreement
                    and json.loads(gate["accepted_designs_json"]) == row["accepted_designs"] == accepted
                    and summary["accepted_after_call"] == str(design in accepted)
                    and summary["meets_target"] == str(meets[engine])
                    and float(summary["margin_pp"]) == metrics["pce_pct"]-target,
                    f"Critic or table at event {n}")
            if accepted:
                require(all(result[k] == v for k, v in row.items() if k not in ("call", "agent")), "Final critic mismatch")
            pending = None
    require(all(next(table, None) is None for table in (measurements, combined, native_samples, gates)),
            "Extra table rows")
    require(pending is None and accepted and result["accepted_designs"] == accepted
            and result["status"] == "TARGET_MET" and result["target_pct"] == target
            and result["reference_validated"] and result["measurements"] == active, "Final decision")
    return dict(solver_calls=count, curve_samples=samples, accepted_designs=accepted)


def main():
    events, head = check_journal(check_files())
    result = read(RUN / "result.json")
    require(events[-1][1:] == ("run_status", result), "Result differs from final event")
    p, base, target = policy(events)
    counts = audit(events, result, p, base, target)
    original = read(RUN / "verification.json")
    meta = read(RUN / "provenance.json")
    require(meta["source_doi"] == p["source_doi"] and
            meta["campaign"] == next(row for _, kind, row in events if kind == "campaign"), "Provenance")
    require(original["verified"] and head == original["journal_head"] == meta["journal_head"]
            and original["accepted_designs"] == counts["accepted_designs"] == meta["accepted_designs"]
            and original["status"] == result["status"] == meta["termination"]
            and meta["events"] == len(events) and meta["simulation_calls"] == counts["solver_calls"]
            and meta["curve_samples"] == counts["curve_samples"] and meta["target_pct"] == result["target_pct"],
            "Verification or provenance mismatch")
    print(json.dumps(dict(verified=True, journal_head=head, events=len(events), **counts), indent=2))


if __name__ == "__main__":
    main()

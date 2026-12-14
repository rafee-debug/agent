"""Offline audit of the Saygili export using only the Python standard library."""
import csv
import hashlib
import json
import math
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
HEAD = "949a6224e8e480587ff77a4051839f551cc936650457dcbbe7a28ad3a7534da5"


def require(ok, label):
    if not ok:
        raise ValueError(label)


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def read_csv(path):
    with (HERE / path).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def points(samples, irradiance):
    """Interpolate intercepts and evaluate the highest sampled delivered power."""
    require(all(math.isfinite(v) and math.isfinite(j) for v, j in samples), "Non-finite curve")
    pairs = list(zip(samples, samples[1:]))
    require(all(a[0] < b[0] for a, b in pairs), "Unordered voltage")
    (jsc,) = [j - v*(k-j)/(w-v) for (v, j), (w, k) in pairs if v <= 0 < w]
    (voc,) = [v - j*(w-v)/(k-j) for (v, j), (w, k) in pairs if w > 0 and j > 0 >= k]
    power, vm, jm = max((v*j, v, j) for v, j in samples if v >= 0 and j >= 0)
    return dict(voc_V=voc, jsc_mA_cm2=jsc, ff_pct=100*power/(voc*jsc),
                pce_pct=1000*power/irradiance, vmpp_V=vm, jmpp_mA_cm2=jm)


def main():
    for line in (HERE / "SHA256SUMS").read_text("utf-8").splitlines():
        digest, filename = line.split("  ", 1)
        require(sha(HERE / filename) == digest, filename)
    lock = BASE / "protocol/benchmark-device-v1.json"
    require(sha(lock) == "3a0a5efc19782267e20d29dd3f813a321048724b9d9d95fbd081534263c0ac20", "Protocol")
    p = json.loads(lock.read_bytes())
    base = p["reference_rs_ohm_cm2"]
    target = p["target"]["value"]
    limits = p["absolute_tolerances"]
    db = sqlite3.connect((HERE / "journal.sqlite3").as_uri() + "?mode=ro", uri=True)
    try:
        events = db.execute("SELECT n,utc,kind,payload,prior,sha FROM events ORDER BY n").fetchall()
    finally:
        db.close()
    exports = (HERE / "events.jsonl").read_text("utf-8").splitlines()
    prior = "0"*64
    for index, (e, line) in enumerate(zip(events, exports, strict=True), 1):
        n, utc, kind, body, prev, digest = e
        b = json.loads(body)
        require(n == index and prev == prior, f"Chain at {n}")
        payload = json.dumps([n, utc, kind, b, prev], sort_keys=True, separators=(",", ":"), allow_nan=False)
        require(hashlib.sha256(payload.encode()).hexdigest() == digest, f"Event {n}")
        require(json.loads(line) == dict(n=n, utc=utc, kind=kind, payload=b, prior=prev, sha=digest), f"JSONL {n}")
        for name, file_hash in b.get("files", {}).items():
            require(sha(HERE / name) == file_hash, name)
        prior = digest
    require(prior == HEAD, "Journal head")
    result = json.loads((HERE / "result.json").read_bytes())
    require(events[-1][2] == "run_status" and json.loads(events[-1][3]) == result, "Run status")
    calls = {n: json.loads(b) for n, _, k, b, *_ in events if k == "tool_call"}
    critics = {n: json.loads(b) for n, _, k, b, *_ in events if k == "critic"}
    summary = read_csv("tables/measurements.csv")
    combined = iter(read_csv("tables/curves.csv"))
    count = 0
    cases = {}
    engines = {"solcore", "helioloop_device"}

    def agree(a, b):
        return all(abs(a[k]-b[k]) <= limit for k, limit in limits.items())

    accepted = []
    for entry, row, (n, verdict) in zip(result["measurements"], summary, critics.items(), strict=True):
        call = int(row["call"])
        engine, rs = entry["engine"], entry["rs"]
        require(calls[call] == dict(tool=engine, args={"rs": rs}), f"Call {call}")
        require(verdict["call"] == call and int(row["critic_event"]) == n, f"Critic {n}")
        require(0.20 <= rs <= base and math.isclose(rs*100, round(rs*100)), f"Grid {rs}")
        require((engine, rs, entry["curve"]) == (row["engine"], float(row["rs_ohm_cm2"]), row["curve"]), "Run table")
        raw = read_csv(entry["curve"])
        xy = [(float(s["voltage_V"]), float(s["delivered_mA_cm2"])) for s in raw]
        require(len(xy) == int(row["samples"]), f"Sample count {call}")
        for i, (v, j) in enumerate(xy):
            item = next(combined)
            require((int(item["call"]), int(item["sample"]), item["engine"], float(item["rs_ohm_cm2"])) ==
                    (call, i, engine, rs), f"Sample id {call}/{i}")
            require((float(item["voltage_V"]), float(item["delivered_mA_cm2"]), float(item["power_mW_cm2"])) ==
                    (v, j, v*j), f"Curve {call}/{i}")
        count += len(xy)
        if engine == "helioloop_device":
            folder = (HERE / entry["curve"]).parent
            d = json.loads((folder / "native.json").read_bytes())
            require(xy == [(-v, j*1000) for v, j in zip(d["terminal_voltage_V"],
                    d["current_density_A_cm2"], strict=True)], f"Polarity or units {call}")
            require(d["incident_W_cm2"]*1e4 == p["incident_W_m2"], "Illumination")
            require(json.loads((folder / "project.json").read_bytes())["series"] == rs, "Series resistance")
        m = points(xy, p["incident_W_m2"])
        for k, value in m.items():
            require(abs(entry[k]-value) <= 1e-10 and entry[k] == float(row[k]), f"Metric {call}/{k}")
        pair = cases.setdefault(rs, {})
        require(engine in engines and engine not in pair, "Unknown or repeated engine")
        pair[engine] = m
        baseline = cases.get(base, {})
        ready = set(baseline) == engines and all(agree(x, p["published"]) for x in baseline.values())
        require(ready == verdict["reference_validated"] and (rs == base or ready), "Baseline gate")
        if rs != base and set(pair) == engines and all(x["pce_pct"] >= target for x in pair.values()):
            if agree(pair["solcore"], pair["helioloop_device"]):
                accepted.append(rs)
        require(accepted == verdict["accepted_designs"], f"Acceptance at event {n}")
    require(next(combined, None) is None, "Extra samples")
    require(accepted and accepted == result["accepted_designs"] and result["status"] == "TARGET_MET", "Final gate")
    print(json.dumps(dict(verified=True, journal_head=prior, events=len(events), solver_calls=len(summary),
                          curve_samples=count, accepted_designs=accepted), indent=2))


if __name__ == "__main__":
    main()

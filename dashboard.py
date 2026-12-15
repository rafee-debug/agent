"""Local operator dashboard for the bundled single-junction campaign."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
from html import escape
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from filelock import FileLock

from pvagent.next_protocol import ACTIVE, METRICS, read_draft
from pvagent.planner import IFM_ENDPOINT, IFM_MODEL, Planner, api_endpoint, ifm_keys
from operations import Meter, Vault, activity

ROOT = ACTIVE.parents[1]
PLANNER_KEYS = ("LLM_API_URL", "LLM_MODEL_NAME", "LLM_API_KEY")
METRIC_LABELS = ("Voc (V)", "Jsc (mA/cm²)", "Fill factor (pp)", "PCE (pp)")
ENGINE_NAMES = {"scaps": "SCAPS-1D", "solcore": "Solcore", "helioloop_device": "helioloop_device"}


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_suffix(".tmp")
    staging.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    staging.replace(path)


def recorded_run(folder):
    """Read one completed result or the latest recorded critic event of an active run."""
    journal = folder / "journal.sqlite3"
    last = None
    verdict = {}
    if journal.is_file():
        with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute("SELECT n, utc, kind, payload FROM events ORDER BY n DESC LIMIT 1").fetchone()
            if row:
                last = dict(zip(("n", "utc", "kind", "payload"), row))
                last["payload"] = json.loads(last["payload"])
            row = db.execute("SELECT payload FROM events WHERE kind IN ('critic', 'run_status') "
                             "ORDER BY n DESC LIMIT 1").fetchone()
            if row:
                verdict = json.loads(row[0])
    result = folder / "result.json"
    if result.is_file() and not last:
        verdict = json.loads(result.read_bytes())
    return last, verdict


def baseline_engines(verdict):
    checks = verdict.get("reproduction", {})
    engines = []
    for engine, label in ENGINE_NAMES.items():
        if engine in checks:
            check = checks[engine]
            status = check.get("status") or ("passed" if check.get("passed") else "missed")
            engines.append(f"{label} ({status})")
    if not engines:
        recorded = {m.get("engine", m.get("tool")) for m in verdict.get("measurements", [])}
        engines = [label for engine, label in ENGINE_NAMES.items() if engine in recorded]
    return ", ".join(engines) or "—"


class Dashboard:
    def __init__(self, root=ROOT, *, tunnel_key=None):
        self.root = root.resolve()
        self.draft_file = self.root / "runs/.dashboard/next-protocol.json"
        self.planner = {name: os.environ.get(name, "") for name in PLANNER_KEYS}
        self.tunnel_key = tunnel_key
        self.meter = Meter()
        self.operational = {}
        self.vault = Vault(self.draft_file.with_name("keys.bin"), os.getenv("HELIOLOOP_VAULT_KEY"))
        initial = json.loads(os.getenv("IFM_API_KEYS", "[]"))
        if os.getenv("IFM_API_KEY"):
            initial = [os.environ["IFM_API_KEY"], *initial]
        self.keys = list(ifm_keys(self.vault.load(initial)))
        if tunnel_key or self.keys:
            self.configure_ifm()
        self.token = secrets.token_urlsafe(24)
        self.run = None
        self.process = None

    def configure_ifm(self):
        self.planner = {"LLM_API_URL": IFM_ENDPOINT, "LLM_MODEL_NAME": IFM_MODEL,
                        "LLM_API_KEY": self.keys[0] if self.keys else "",
                        "IFM_API_KEYS": json.dumps(self.keys[1:])}

    def change_keys(self, form):
        if self.process and self.process.poll() is None:
            raise ValueError("Wait for the current process to finish before changing credentials")
        keys = list(self.keys)
        if form.get("remove"):
            slot = int(form["remove"]) - 1
            if not 0 <= slot < len(keys):
                raise ValueError("Unknown credential")
            keys.pop(slot)
        else:
            keys.append(form["new_key"].strip())
        keys = list(ifm_keys(keys))
        self.vault.save(keys)
        self.keys = keys
        self.configure_ifm()

    def health(self):
        status = self.meter.sample(self)
        if self.run:
            try:
                last, verdict = recorded_run(self.run)
                status.update(activity(self.run))
            except (OSError, ValueError, sqlite3.Error):
                return {**status, **self.operational, "journal_status": "unavailable"}
            status.update(last_event={k: last[k] for k in ("n", "kind", "utc")} if last else None,
                          verdict=verdict.get("status"))
        return {**status, **self.operational}

    def draft(self):
        if self.draft_file.exists():
            return read_draft(json.loads(self.draft_file.read_bytes()))
        protocol = json.loads((self.root / "protocol" / ACTIVE.name).read_bytes())
        return {"source_doi": protocol["source_doi"], "absolute_tolerances": protocol["absolute_tolerances"],
                "target_pct": protocol["target"]["value"]}

    def save(self, form):
        if self.tunnel_key:
            raise ValueError("The scheduled worker accepts reviewed IFM missions only")
        tolerances = {metric: float(form[metric]) for metric in METRICS}
        draft = read_draft({"source_doi": form["source_doi"].strip(), "absolute_tolerances": tolerances,
                            "target_pct": float(form["target_pct"])})
        updated = {**self.planner, "LLM_API_URL": form["LLM_API_URL"].strip(),
                   "LLM_MODEL_NAME": form["LLM_MODEL_NAME"].strip()}
        if form["LLM_API_KEY"]:
            updated["LLM_API_KEY"] = form["LLM_API_KEY"].strip()
        if self.keys:
            self.configure_ifm()
            updated = self.planner
        elif not form["LLM_API_KEY"] and updated["LLM_API_URL"] != self.planner["LLM_API_URL"]:
            updated["LLM_API_KEY"] = ""
        # The protocol can be saved before the planner is configured.
        if updated["LLM_API_URL"]:
            api_endpoint(updated["LLM_API_URL"])
        atomic_json(self.draft_file, draft)
        self.planner = updated

    def launch(self):
        if self.process and self.process.poll() is None:
            raise ValueError("A dashboard run is already active.")
        Planner.from_env(self.planner)
        name = "dashboard-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = self.root / "runs" / name
        folder.mkdir(parents=True)
        snapshot = folder / "submitted-protocol.json"
        atomic_json(snapshot, self.draft())
        self.start(folder, "run", "--next-protocol", str(snapshot))

    def start(self, folder, command, *extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("MODAL_", "HELIOLOOP_", "IFM_", "LLM_"))}
        if command == "run":
            env.update(self.planner)
        if self.tunnel_key:
            atomic_json(self.draft_file.with_name("current.json"),
                        dict(folder=folder.name, command=command, extra=extra))
        with (folder / "campaign.log").open("ab") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-B", "-m", "pvagent", command, "--run-dir", str(folder), *extra],
                cwd=self.root, env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        self.run = folder

    def discover(self, question):
        if self.process and self.process.poll() is None:
            raise ValueError("A dashboard run is already active.")
        question = " ".join(question.split())
        if not 3 <= len(question) <= 500:
            raise ValueError("Enter a topic of 3 to 500 characters.")
        name = "topic-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = self.root / "runs" / name
        folder.mkdir(parents=True)
        self.start(folder, "discover", "--topic=" + question)

    def run_folder(self, name):
        folder = next((p for p in self.available_runs() if p.relative_to(self.root).as_posix() == name), None)
        if not folder or folder.parent != self.root / "runs" or folder.is_symlink():
            raise ValueError("Select a local run.")
        return folder

    def review(self, form, *, adding=False):
        from pvagent.__main__ import manifest
        from pvagent.journal import Journal
        from pvagent.review import confirm, supplement
        if self.process and self.process.poll() is None:
            raise ValueError("A dashboard run is already active.")
        if not adding:
            self.require_ifm()
        folder = self.run_folder(form["run"])
        with FileLock(str(folder / ".run.lock"), timeout=1):
            journal = Journal(folder)
            with closing(journal.db):
                if adding:
                    device = {"project": json.loads(form["project"]), "composition": form["composition"],
                              "hill_formula": form["hill_formula"], "device_bias_sign": int(form["polarity"]),
                              "spectrum": form["spectrum"], "incident_W_m2": 1000,
                              "two_diode_SI": {key: float(form[key]) for key in DIODE_FIELDS},
                              "series_resistances_ohm_cm2": [float(rs) for rs in form["variants"].split(",") if rs.strip()]}
                    device["designs"] = json.loads(form.get("designs") or "[]")
                    if any(form.get("published_" + k, "") for k in METRICS):
                        device["published"] = {k: float(form["published_" + k]) for k in METRICS}
                    supplement(journal, ticket=form["ticket"], choice=int(form["choice"]),
                               citation=form["citation"], device=device, inputs=manifest()["inputs"])
                    self.run = folder
                    self.process = None
                    return
                confirm(journal, approved=form.get("approval") == "yes", ticket=form["ticket"],
                        choice=int(form["choice"]), target=float(form["target_pct"]),
                        tolerances={k: float(form[k]) for k in METRICS}, inputs=manifest()["inputs"])
        self.start(folder, "run")

    def require_ifm(self):
        planner = Planner.from_env(self.planner)
        if (planner.endpoint, planner.model) != (IFM_ENDPOINT, IFM_MODEL):
            raise ValueError("Configure IFM K2 Horizon before confirming the topic")

    def resume_run(self, form):
        if self.process and self.process.poll() is None:
            raise ValueError("A dashboard run is already active")
        folder = self.run_folder(form["run"])
        from pvagent.journal import Journal
        journal = Journal(folder)
        with closing(journal.db):
            journal.verify()
            if not journal.latest("human_confirmation")[0] or not journal.latest("next_protocol_lock")[0]:
                raise ValueError("A reviewed protocol is required")
        self.require_ifm()
        self.start(folder, "run")

    def confirm(self, form):
        self.review(form)

    def available_runs(self):
        found = []
        for parent in ("evidence", "runs"):
            for folder in (self.root / parent).glob("*"):
                if not folder.is_dir() or not folder.resolve().is_relative_to(self.root / parent):
                    continue
                try:
                    last, _ = recorded_run(folder)
                except (OSError, sqlite3.Error, ValueError):
                    continue
                if last or (folder / "result.json").is_file() or (folder / "campaign.log").is_file():
                    timestamp = last["utc"] if last else datetime.fromtimestamp(
                        folder.stat().st_mtime, timezone.utc).isoformat()
                    found.append((timestamp, folder))
        return [folder for _, folder in sorted(found, reverse=True)]

    def mask(self, text):
        for key in sorted([*self.keys, self.planner["LLM_API_KEY"]], key=len, reverse=True):
            if key:
                text = text.replace(key, "[redacted]")
        return text


STYLE = """
:root {color-scheme: light; --ink:#142924; --sub:#455e55; --line:#d5dfd7;
       --pine:#184b3b; --cream:#f4f7f0; --paper:#fff; --warn:#8a3b16;}
* {box-sizing:border-box} body {margin:0;background:var(--cream);color:var(--ink);
font:15px/1.5 'Segoe UI',system-ui,sans-serif}
header {background:#122b23;color:#fff;padding:27px max(24px,calc((100vw - 1120px)/2));}
header span {letter-spacing:.09em;font-size:13px;font-weight:650;color:#bbd9b9;}
h1 {margin:2px 0 0; font-size:clamp(27px,4vw,39px);font-weight:650;letter-spacing:-.045em}
main {max-width:1168px;margin:0 auto;padding:24px;display:grid;grid-template-columns:minmax(0,1.23fr) minmax(0,1fr);gap:20px;align-items:start}
section {border:1px solid var(--line);border-radius:14px;background:var(--paper);padding:21px;min-width:0;}
h2 {margin:0 0 12px;font-size:20px;letter-spacing:-.025em} h3 {margin:14px 0 7px;font-size:15px;}
p {margin:8px 0} a {color:var(--pine)} label {display:block;font-weight:600}
input,select,button {font:inherit;border-radius:7px;padding:7px 10px;min-width:0}
input,select {border:1px solid #9eb1a7;background:white;color:var(--ink);width:100%;margin:3px 0 9px}
button {border:1px solid var(--pine);color:var(--pine);background:white;font-weight:650;cursor:pointer;}
button.primary {background:var(--pine);color:white} button:hover {filter:brightness(.93)}
.actions {display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 0}
.runpick {display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:8px}
.runpick select {margin:0} .metrics {display:grid;grid-template-columns:1fr 1fr;gap:0 12px}
.verdict {font:650 14px/1.4 ui-monospace,Consolas,monospace;display:inline-block;border-radius:5px;
padding:5px 9px;background:#e4efe5;color:#234a33;margin:12px 0 5px;overflow-wrap:anywhere}
.verdict.fail {background:#f9ebe0;color:var(--warn)}
small,.source {display:block;color:var(--sub);line-height:1.45} .source {margin-top:13px}
.diagnosis {border-left:3px solid #b56a3a;padding:0 0 0 10px;color:#653c2b;overflow-wrap:anywhere}
dl {margin:7px 0 12px;display:grid;grid-template-columns:max-content minmax(0,1fr);gap:5px 13px}
dt {font-weight:620} dd {margin:0;overflow-wrap:anywhere} summary {cursor:pointer;font-weight:600}
pre {background:#f1f4ee;border-radius:7px;padding:10px;white-space:pre-wrap;overflow-wrap:anywhere;
max-height:280px;overflow:auto;font-size:12px}
.notice {grid-column:1/-1;background:#e4efe5;border-radius:7px;padding:9px 12px;margin:0}
.notice.error {background:#f9ebe0;color:var(--warn)}
.evidence {grid-column:1/-1} :focus-visible {outline:2px solid #237752;outline-offset:2px}
.topic {grid-column:1/-1;border-top:4px solid var(--pine)}
.topic form.search {display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.search input {flex:1 1 330px;margin:0} .topic small {margin-top:7px}
input[type=radio],input[type=checkbox] {width:auto;accent-color:var(--pine);margin-right:7px}
.candidate {background:#f4f7f0;padding:14px;border-radius:9px;margin:10px 0;overflow-wrap:anywhere}
.facts {display:flex;gap:8px 24px;flex-wrap:wrap;font-variant-numeric:tabular-nums;margin:9px 0}
.limits {display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}
.source-list {max-height:320px;overflow:auto;overflow-wrap:anywhere}
.source-list article {border-top:1px solid var(--line);padding:10px 0}
.review label {font-size:14px} .review button {margin-top:10px}
.review textarea {border:1px solid #9eb1a7;border-radius:7px;padding:9px;width:100%;min-height:110px}
.review details {margin:10px 0}
.download {display:inline-block;font-weight:650;margin-top:10px}
@media(max-width:780px) {main {grid-template-columns:1fr;padding:16px} section {padding:16px}}
"""


DIODE_FIELDS = {"jsc": "Photocurrent (A/m²)", "j01": "J01 (A/m²)", "j02": "J02 (A/m²)",
                "n1": "Ideality n1", "n2": "Ideality n2", "R_shunt": "Shunt (Ω·m²)"}


def supplemental_form(review, hidden):
    options = "".join(f'<option value="{i}">{escape(p["doi"])} · {escape(p["title"])}</option>'
                      for i, p in enumerate(review["candidates"]) if p["model"] != "bundled")
    if not options:
        return ""
    diode = "".join(f'<label>{label}<input name="{k}" type="number" step="any" required></label>'
                    for k, label in DIODE_FIELDS.items())
    metrics = "".join(f'<label>{label}<input name="published_{k}" type="number" step="any"></label>'
                      for k, label in zip(METRICS, ("Voc (V)", "Jsc (mA/cm²)", "FF (%)", "PCE (%)")))
    return f"""<details><summary>Add published inputs for a reference</summary>
<form method="post">{hidden}
<p>Use the same published device and conditions for both models. The proposal will return for review.</p>
<label>Paper<select name="choice" required><option value="">Select a reference</option>{options}</select></label>
<label>Dataset or table citation<input name="citation" required maxlength="500"></label>
<div class="limits"><label>Composition<input name="composition" required></label>
<label>Hill formula<input name="hill_formula" required></label>
<label>Bias sign<select name="polarity" required><option value="">Choose</option>
<option value="-1">−1</option><option value="1">+1</option></select></label></div>
<label>Native simulator project JSON<textarea name="project" required></textarea></label>
<h3>Solcore two-diode inputs</h3><div class="limits">{diode}</div>
<h3>Published measurements</h3><small>Enter all four from one cited dataset, or leave all blank to use the extracted set.</small>
<div class="limits">{metrics}</div>
<label>Screening resistances (Ω·cm², comma separated)<input name="variants"></label>
<label>Additional cited native designs (optional JSON array)<textarea name="designs"></textarea></label>
<label><input name="spectrum" type="checkbox" value="AM1.5G" required>These data use AM1.5G at 1,000 W/m² and 300 K.</label>
<button name="action" value="supplement">Update proposal for review</button></form></details>"""


def review_panel(app, folder, last):
    if not last or last["kind"] != "protocol_proposal":
        return ""
    review = last["payload"]
    with closing(sqlite3.connect((folder / "journal.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
        ticket, = db.execute("SELECT sha FROM events WHERE n=?", (last["n"],)).fetchone()
        searches = []
        for call, response, data in db.execute(
                "SELECT a.payload,b.kind,b.payload FROM events a JOIN events b "
                "ON json_extract(b.payload,'$.call')=a.n WHERE a.kind='discovery_call' "
                "AND b.kind IN ('discovery_error','discovery_result') ORDER BY a.n"):
            action = json.loads(call)
            result = json.loads(data)
            output = result.get("output", {})
            if response == "discovery_error":
                outcome = "unavailable (" + result["error_type"] + ")"
            else:
                outcome = output.get("provider", action["tool"])
                for key in ("papers", "entries", "urls", "devices"):
                    if key in output:
                        outcome += f' · {len(output[key])} {key}'
                        break
            searches.append(f'<li>{escape(action["tool"])} · {escape(outcome)}</li>')

    ready, incomplete = [], []
    for i, record in enumerate(review["candidates"]):
        doi = record["doi"]
        link = f'<a href="https://doi.org/{quote(doi, safe="/")}" target="_blank" rel="noopener">{escape(doi)}</a>'
        source = f'{link} · {escape(record["provider"])} · journal #{record["source_event"]}'
        facts = "".join(f'<span>{label} <b>{escape(str(record["published"].get(k, "—")))}</b></span>'
                        for k, label in zip(METRICS, ("Voc (V)", "Jsc (mA/cm²)", "FF (%)", "PCE (%)")))
        title = escape(record["title"])
        spans = escape(" · ".join(record.get("excerpts", {}).values()))
        if record["runnable"]:
            variants = record.get("variants")
            domain = (", ".join(map(str, variants)) if variants is not None else "0.20–3.67 in 0.01 steps")
            inputs = ""
            if record["model"] == "native":
                with closing(sqlite3.connect((folder/"journal.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
                    payload, = db.execute("SELECT payload FROM events WHERE n=?", (record["source_event"],)).fetchone()
                data = json.loads(payload)["output"]["devices"][record["record"]]["record"]
                inputs = "<details><summary>Review complete simulation inputs and variants</summary><pre>" + escape(
                    json.dumps(data, indent=2)) + "</pre></details>"
            ready.append(f"""<div class="candidate"><label><input type="radio" name="choice" value="{i}"
required>{title}</label>{source}<div class="facts">{facts}</div>
<small>Reference {record["reference_rs"]} Ω·cm² · Screening {escape(domain)} Ω·cm²</small>
<small>{escape(record["source"])} · {escape(record["hill_formula"])} {spans}</small>{inputs}</div>""")
        else:
            issues = ["No matching simulation inputs"]
            if record["missing_metrics"]:
                issues.append("missing " + ", ".join(record["missing_metrics"]))
            if record.get("ambiguous"):
                issues.append("ambiguous " + ", ".join(record["ambiguous"]))
            incomplete.append(f'<article><b>{title}</b><br>{source}<div class="facts">{facts}</div>'
                              f'<small>{escape(" · ".join(issues))}</small><small>{spans}</small></article>')
    evidence = (f'<details><summary>Source searches ({len(searches)})</summary><ul>{"".join(searches)}</ul></details>'
                f'<details><summary>References needing more evidence ({len(incomplete)})</summary>'
                f'<div class="source-list">{"".join(incomplete)}</div></details>')
    hidden = (f'<input type="hidden" name="token" value="{app.token}">'
              f'<input type="hidden" name="run" value="{escape(folder.relative_to(app.root).as_posix())}">'
              f'<input type="hidden" name="ticket" value="{ticket}">')
    header = f'<section class="evidence review"><h2>Review proposed protocol</h2><p>{escape(review["topic"])}</p>'
    evidence += supplemental_form(review, hidden)
    if not ready:
        return header + '<p>No complete, matched device inputs were found. No target was locked.</p>' + evidence + '</section>'
    limits = "".join(f'<label>{label}<input name="{k}" type="number" required step="any" min="0" '
                     f'max="{review["absolute_tolerances"][k]}" value="{review["absolute_tolerances"][k]}"></label>'
                     for k, label in zip(METRICS, METRIC_LABELS))
    picker = "Configured action picker required"
    return header + evidence + f"""<form method="post">{hidden}<h3>Select one published reference</h3>
{"".join(ready)}<h3>Absolute tolerances and proposed target</h3>
<div class="limits">{limits}<label>Target PCE (%)<input type="number" name="target_pct" step="any" required
min="0" max="100" value="{review["suggested_target_pct"]}"></label></div>
<small>AM1.5G · 300 K · 1,000 W/m² · {picker}. You may tighten tolerances. Both engines must meet the target.</small>
<label><input type="checkbox" name="approval" value="yes" required>I confirm this reference, target and limits.</label>
<button class="primary" name="action" value="confirm">Lock protocol and start campaign</button></form></section>"""


def render(app, selected, message="", error=False):
    folders = app.available_runs()
    folder = next((p for p in folders if p.relative_to(app.root).as_posix() == selected), None)
    if folder is None:
        folder = folders[0] if folders else None
    last, verdict = recorded_run(folder) if folder else (None, {})
    snapshot = folder / "inputs/next-protocol.json" if folder else None
    locked = json.loads(snapshot.read_bytes()) if snapshot and snapshot.is_file() else None
    process_code = app.process.poll() if folder and folder == app.run and app.process else None
    active = folder and folder == app.run and app.process is not None and process_code is None
    status = ("RUNNING" if active and (not last or last["kind"] != "run_status")
              else verdict.get("status") or "NO RECORDED VERDICT")
    if last and last["kind"] == "protocol_proposal":
        status = last["payload"]["status"]
    diagnosis = verdict.get("message")
    tandem_checks = verdict.get("reproduction", {}).get("checks", {})
    recorded_misses = {metric: check for metric, check in tandem_checks.items() if check.get("passed") is False}
    foot = ""
    if locked:
        foot = f'<p class="source">Run reference DOI {escape(locked["source_doi"])} · '
        foot += f'Target {escape(str(locked["target_pct"]))}%</p>'
    if folder and locked and folder.name.startswith("topic-") and not active and status != "TARGET_MET":
        foot += (f'<form method="post"><input type="hidden" name="token" value="{app.token}">'
                 f'<input type="hidden" name="run" value="{escape(folder.relative_to(app.root).as_posix())}">'
                 '<button name="action" value="resume">Resume or verify reviewed run</button></form>')
    if folder and (folder / "finding.md").is_file() and last and last["kind"] == "run_status":
        link = "/finding?" + urlencode({"run": folder.relative_to(app.root).as_posix()})
        foot += f'<a class="download" href="{escape(link)}">Read finding.md</a>'
    if folder and (folder / "archive.json").is_file() and verdict.get("status") == "TARGET_MET":
        link = "/archive?" + urlencode({"run": folder.relative_to(app.root).as_posix()})
        foot += f'<a class="download" href="{escape(link)}">Download verified evidence ZIP</a>'
    elif status == "TARGET_MET" and active:
        foot += '<p>Archivist is verifying and packaging the evidence.</p>'
    if process_code and (not verdict.get("status") or status == "TARGET_MET"):
        with (folder / "campaign.log").open("rb") as stream:
            stream.seek(max(0, stream.seek(0, 2) - 4000))
            log = stream.read().decode("utf-8", errors="replace")
        foot += f'<details open><summary>Runner output · exit {process_code}</summary><pre>{escape(app.mask(log))}</pre></details>'
    options = []
    for run in folders:
        name = escape(run.relative_to(app.root).as_posix())
        mark = " selected" if run == folder else ""
        options.append(f'<option value="{name}"{mark}>{name}</option>')
    run_picker = ""
    if options:
        run_picker = ('<form class="runpick" method="get"><select name="run" aria-label="Recorded run">'
                      + "".join(options) + '</select><button>View / refresh</button></form>')
    event = "No journal entry"
    if last:
        event = f'<details><summary>#{last["n"]} · {escape(last["kind"])} · {escape(last["utc"])}</summary>'
        event += f'<pre>{escape(app.mask(json.dumps(last["payload"], indent=2, ensure_ascii=False)))}</pre></details>'
    accepted = verdict.get("accepted_designs")
    if accepted is None and "screened" in verdict:
        accepted = [design for design, check in verdict["screened"].items() if check.get("passed") is True]
    agrees = escape(json.dumps(accepted, ensure_ascii=False)) if accepted is not None else "—"
    draft = app.draft()
    tolerance_fields = []
    for key, label in zip(METRICS, METRIC_LABELS):
        tolerance_fields.append(f'<label>{label}<input name="{key}" type="number" min="0" step="any" '
                                f'value="{draft["absolute_tolerances"][key]}" required></label>')
    paper_lines = (app.root / "PAPER.md").read_text(encoding="utf-8").splitlines()
    heading = next((line.removeprefix("### ") for line in paper_lines if line.startswith("### Engine change")),
                   "Reproduction-gated screening of photovoltaic devices")
    notice = f'<p role="status" class="notice{" error" if error else ""}">{escape(app.mask(message))}</p>' if message else ""
    alert = ' fail' if status in ("REPRODUCTION_FAILED", "BLOCKED", "REFERENCE_METRICS_INCONSISTENT") else ""
    diagnosis_html = f'<p class="diagnosis">{escape(app.mask(str(diagnosis)))}</p>' if diagnosis else ""
    if recorded_misses:
        diagnosis_html += '<details><summary>Recorded baseline misses</summary><pre>'
        diagnosis_html += escape(json.dumps(recorded_misses, indent=2)) + '</pre></details>'
    review = review_panel(app, folder, last)
    remove = "".join(f'<button name="remove" value="{i}" formnovalidate>Remove key {i}</button>'
                     for i in range(1, len(app.keys)+1))
    persistence = "Encrypted storage" if app.vault.cipher else "Session only"
    health = escape(json.dumps(app.health(), indent=2))
    refresh = '<meta http-equiv="refresh" content="8">' if active and not review else ""
    settings = "" if app.tunnel_key else f"""<section aria-labelledby="settings-heading"><h2 id="settings-heading">Next single-junction run</h2>
<form method="post"><input type="hidden" name="token" value="{app.token}">
<label>Reference DOI<input name="source_doi" value="{escape(draft['source_doi'])}" required maxlength="256"></label>
<small>DOI used for literature lookup. The bundled device deck and baseline measurements are fixed.</small>
<h3>Absolute tolerances</h3><div class="metrics">{''.join(tolerance_fields)}</div>
<label>Efficiency target (%)<input name="target_pct" type="number" min="0" max="100" step="any"
value="{draft['target_pct']}" required></label>
<h3>Action picker</h3>
<label>API URL<input name="LLM_API_URL" type="url" value="{escape(app.planner['LLM_API_URL'])}"></label>
<label>Model name<input name="LLM_MODEL_NAME" value="{escape(app.planner['LLM_MODEL_NAME'])}"></label>
<label>API key<input name="LLM_API_KEY" type="password" autocomplete="off"></label>
<small>{'Key set for this session. Leave blank to keep it.' if app.planner['LLM_API_KEY'] else 'Key is held in memory for this session.'}</small>
<div class="actions"><button name="action" value="save">Save settings</button>
<button class="primary" name="action" value="run">Save and start run</button></div></form></section>
"""
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HelioLoop · Research dashboard</title>{refresh}<style>{STYLE}</style></head>
<body><header><span>HELIOLOOP</span><h1>Research dashboard</h1></header>
<main>{notice}
<section><h2>Compute</h2><a href="/status">Live status JSON</a><pre>{health}</pre></section>
<section><h2>IFM credentials</h2><p>{IFM_MODEL} · {len(app.keys)} configured · {persistence}</p>
<form method="post"><input type="hidden" name="token" value="{app.token}">
<input type="hidden" name="action" value="credentials">
<label>New API key<input name="new_key" type="password" autocomplete="off" required></label>
<button>Add IFM key</button>{remove}</form></section>
<section class="topic"><h2>Start with a research question</h2>
<form class="search" method="post"><input type="hidden" name="token" value="{app.token}">
<input aria-label="Research question" name="topic" required minlength="3" maxlength="500"
placeholder="How does series resistance affect mixed tin–lead perovskite cells?">
<button class="primary" name="action" value="discover">Find references</button></form>
<small>The literature role records source searches. You review the reference and target before any simulation.</small></section>
{review}
<section aria-labelledby="run-heading"><h2 id="run-heading">Run status</h2>{run_picker}
<div class="verdict{alert}">{escape(status)}</div>
<dl><dt>Baseline engines</dt><dd>{escape(baseline_engines(verdict))}</dd>
<dt>Accepted designs</dt><dd><code>{agrees}</code></dd></dl>
{diagnosis_html}{foot}
<h3>Last journal entry</h3>{event}</section>
{settings}
<section class="evidence"><h2>Research write-up</h2><a href="/paper">{escape(heading)} · PAPER.md</a></section>
</main></body></html>"""
    return page


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def local_request(self):
        key = self.server.app.tunnel_key
        if key:
            return secrets.compare_digest(self.headers.get("X-Lab-Tunnel", "").encode(), key.encode())
        port = self.server.server_port
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def send(self, status, body, kind="text/html"):
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                         "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if not self.local_request():
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        url = urlsplit(self.path)
        app = self.server.app
        if url.path == "/status":
            self.send(HTTPStatus.OK, json.dumps(app.health()), "application/json")
        elif url.path == "/finding":
            from pvagent.journal import Journal
            from pvagent.next_protocol import load_next_protocol
            from pvagent.studies import load_study
            from pvagent.finding import finding
            try:
                folder = app.run_folder(parse_qs(url.query).get("run", [""])[0])
                text = (folder / "finding.md").read_text(encoding="utf-8")
                journal = Journal(folder)
                with closing(journal.db):
                    journal.verify()
                    protocol = load_next_protocol(journal, load_study(journal))
                    from pvagent.__main__ import verify
                    verify(journal, protocol)
                    if text != finding(list(journal.events()), protocol):
                        raise ValueError("Finding differs from evidence")
            except (ValueError, KeyError, OSError, sqlite3.Error):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send(HTTPStatus.OK, text, "text/plain")
        elif url.path == "/archive":
            from pvagent.archivist import destination
            from pvagent.physics import digest
            try:
                folder = app.run_folder(parse_qs(url.query).get("run", [""])[0])
                receipt = json.loads((folder / "archive.json").read_bytes())
                path = destination(folder)
                last, result = recorded_run(folder)
                if (not path.resolve().is_relative_to(app.root / "runs") or path.is_symlink()
                        or not receipt["verified"] or result["status"] != "TARGET_MET"
                        or last["kind"] != "run_status" or digest(path) != receipt["sha256"]):
                    raise ValueError("Invalid evidence archive")
            except (ValueError, KeyError, OSError, sqlite3.Error):
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", 'attachment; filename="helioloop-evidence.zip"')
            self.send_header("Content-Length", str(path.stat().st_size))
            self.end_headers()
            with path.open("rb") as stream:
                shutil.copyfileobj(stream, self.wfile)
        elif url.path == "/paper":
            self.send(HTTPStatus.OK, (app.root / "PAPER.md").read_text(encoding="utf-8"), "text/plain")
        elif url.path == "/":
            query = parse_qs(url.query)
            selected = query.get("run", [""])[0]
            message = "Settings saved." if "saved" in query else ""
            try:
                self.send(HTTPStatus.OK, render(app, selected, message))
            except (OSError, sqlite3.Error, ValueError) as exc:
                self.send(HTTPStatus.SERVICE_UNAVAILABLE, app.mask(str(exc)), "text/plain")
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self):
        origin = f"http://{self.headers['Host']}"
        if not self.local_request() or self.headers.get("Origin", origin) != origin:
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if self.path != "/" or self.headers.get_content_type() != "application/x-www-form-urlencoded":
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        app = self.server.app
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 6_000_000:
                raise ValueError("Invalid settings form length.")
            form = {key: values[0] for key, values in parse_qs(
                self.rfile.read(length).decode("utf-8"), keep_blank_values=True, max_num_fields=32).items()}
            if not secrets.compare_digest(form.pop("token", "").encode(), app.token.encode()):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            action = form.get("action")
            if action == "credentials":
                app.change_keys(form)
            elif action == "resume":
                app.resume_run(form)
            elif action == "discover":
                app.discover(form["topic"])
            elif action == "supplement":
                app.review(form, adding=True)
            elif action == "confirm":
                app.confirm(form)
            elif action in {"save", "run"}:
                app.save(form)
                if action == "run":
                    app.launch()
            else:
                raise ValueError("Unknown dashboard action.")
            destination = "/?saved=1" if action in ("save", "credentials") else "/?" + urlencode({
                "run": app.run.relative_to(app.root).as_posix()})
        except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as exc:
            self.send(HTTPStatus.BAD_REQUEST, render(app, "", str(exc), error=True))
            return
        if app.tunnel_key:
            app.operational["dirty"] = True
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", destination)
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with HTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.app = Dashboard()
        print(f"http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()

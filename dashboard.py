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
import sqlite3
import subprocess
import sys
from urllib.parse import parse_qs, urlencode, urlsplit

from pvagent.next_protocol import ACTIVE, METRICS, read_draft
from pvagent.planner import Planner, api_endpoint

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
    if result.is_file():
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
    def __init__(self, root=ROOT):
        self.root = root.resolve()
        self.draft_file = self.root / "runs/.dashboard/next-protocol.json"
        self.planner = {name: os.environ.get(name, "") for name in PLANNER_KEYS}
        self.token = secrets.token_urlsafe(24)
        self.run = None
        self.process = None

    def draft(self):
        if self.draft_file.exists():
            return read_draft(json.loads(self.draft_file.read_bytes()))
        protocol = json.loads((self.root / "protocol" / ACTIVE.name).read_bytes())
        return {"source_doi": protocol["source_doi"], "absolute_tolerances": protocol["absolute_tolerances"],
                "target_pct": protocol["target"]["value"]}

    def save(self, form):
        tolerances = {metric: float(form[metric]) for metric in METRICS}
        draft = read_draft({"source_doi": form["source_doi"].strip(), "absolute_tolerances": tolerances,
                            "target_pct": float(form["target_pct"])})
        updated = {**self.planner, "LLM_API_URL": form["LLM_API_URL"].strip(),
                   "LLM_MODEL_NAME": form["LLM_MODEL_NAME"].strip()}
        if form["LLM_API_KEY"]:
            updated["LLM_API_KEY"] = form["LLM_API_KEY"].strip()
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
        with (folder / "campaign.log").open("wb") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-B", "-m", "pvagent", "run", "--run-dir", str(folder),
                 "--next-protocol", str(snapshot)],
                cwd=self.root, env={**os.environ, **self.planner},
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        self.run = folder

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
        key = self.planner["LLM_API_KEY"]
        return text.replace(key, "[redacted]") if key else text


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
@media(max-width:780px) {main {grid-template-columns:1fr;padding:16px} section {padding:16px}}
"""


def render(app, selected, message="", error=False):
    folders = app.available_runs()
    folder = next((p for p in folders if p.relative_to(app.root).as_posix() == selected), None)
    if folder is None:
        folder = folders[0] if folders else None
    last, verdict = recorded_run(folder) if folder else (None, {})
    snapshot = folder / "inputs/next-protocol.json" if folder else None
    locked = json.loads(snapshot.read_bytes()) if snapshot and snapshot.is_file() else None
    process_code = app.process.poll() if folder and folder == app.run and app.process else None
    status = verdict.get("status") or ("RUNNING" if folder and folder == app.run and process_code is None
                                      else "NO RECORDED VERDICT")
    diagnosis = verdict.get("message")
    tandem_checks = verdict.get("reproduction", {}).get("checks", {})
    recorded_misses = {metric: check for metric, check in tandem_checks.items() if check.get("passed") is False}
    foot = ""
    if locked:
        foot = f'<p class="source">Run reference DOI {escape(locked["source_doi"])} · '
        foot += f'Target {escape(str(locked["target_pct"]))}%</p>'
    if process_code and not verdict.get("status"):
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
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>HelioLoop · Research dashboard</title><style>{STYLE}</style></head>
<body><header><span>HELIOLOOP</span><h1>Research dashboard</h1></header>
<main>{notice}
<section aria-labelledby="run-heading"><h2 id="run-heading">Run status</h2>{run_picker}
<div class="verdict{alert}">{escape(status)}</div>
<dl><dt>Baseline engines</dt><dd>{escape(baseline_engines(verdict))}</dd>
<dt>Accepted designs</dt><dd><code>{agrees}</code></dd></dl>
{diagnosis_html}{foot}
<h3>Last journal entry</h3>{event}</section>
<section aria-labelledby="settings-heading"><h2 id="settings-heading">Next single-junction run</h2>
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
<section class="evidence"><h2>Research write-up</h2><a href="/paper">{escape(heading)} · PAPER.md</a></section>
</main></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def local_request(self):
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
        if url.path == "/paper":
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
            if not 0 < length <= 8192:
                raise ValueError("Invalid settings form length.")
            form = {key: values[0] for key, values in parse_qs(
                self.rfile.read(length).decode("utf-8"), keep_blank_values=True, max_num_fields=20).items()}
            if not secrets.compare_digest(form.pop("token", "").encode(), app.token.encode()):
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            app.save(form)
            destination = "/?saved=1"
            if form.get("action") == "run":
                app.launch()
                destination += "&" + urlencode({"run": app.run.relative_to(app.root).as_posix()})
        except (ValueError, OSError, KeyError) as exc:
            self.send(HTTPStatus.BAD_REQUEST, render(app, "", str(exc), error=True))
            return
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

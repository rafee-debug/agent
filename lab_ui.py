"""Shared presentation layer for the HelioLoop worker and its HTTPS gateway."""

from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode


VIEWS = {
    "overview": "Overview",
    "chat": "Chat Space",
    "agents": "Agent Space",
    "evidence": "Evidence",
    "settings": "Settings",
}

STYLE = """
:root {
  color-scheme: light;
  --ink:#172923; --sub:#536760; --line:#dbe4df; --paper:#fff;
  --pine:#1c5443; --cream:#f3f6f3; --warn:#853c14; --accent:#d8f296;
  font:15px/1.55 'Atkinson Hyperlegible Next','Segoe UI',system-ui,sans-serif;
}
* {box-sizing:border-box}
body {margin:0;color:var(--ink);background:var(--cream)}
a {color:var(--pine);text-decoration-thickness:1px;text-underline-offset:3px}
:focus-visible {outline:2px solid #237752;outline-offset:3px}
.skip {position:absolute;clip-path:inset(50%)} .skip:focus {clip-path:none;z-index:5;background:white;padding:8px}
.layout {min-height:100vh;display:grid;grid-template-columns:224px minmax(0,1fr)}
.sidebar {background:#102b23;color:#e3f1e9;padding:28px 18px;display:flex;flex-direction:column;gap:30px}
.brand {display:flex;align-items:center;gap:11px;color:#fff;text-decoration:none;font-size:20px;font-weight:750}
.brand-mark {width:28px;height:28px;border:2px solid var(--accent);border-radius:50%;display:grid;place-items:center}
.brand-mark::after {content:"";width:11px;height:11px;background:var(--accent);border-radius:50%}
.sidebar nav {display:grid;gap:5px}
.sidebar nav a {color:#c9ded4;text-decoration:none;padding:9px 12px;border-radius:8px}
.sidebar nav a:hover {background:#204438;color:white}
.sidebar nav a[aria-current="page"] {color:#142b21;background:var(--accent);font-weight:750}
.sidebar-foot {margin-top:auto;color:#afc7ba;font-size:.84rem}
.stage {min-width:0}
.topline {background:#fff;border-bottom:1px solid var(--line);padding:12px clamp(16px,4vw,55px);
  display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap;color:var(--sub)}
.status {display:inline-flex;align-items:center;gap:7px;color:var(--ink);font-size:.85rem;font-weight:700}
.status::before {content:"";width:8px;height:8px;background:#b18232;border-radius:50%}
.status.live::before {background:#38835e}
main {width:min(1240px,100%);margin:auto;padding:28px clamp(16px,4vw,55px) 48px}
.page-head {margin-bottom:22px;display:flex;justify-content:space-between;align-items:end;gap:14px;flex-wrap:wrap}
h1 {font-size:clamp(29px,4vw,42px);letter-spacing:-.045em;margin:0;line-height:1.12}
h2 {margin:0 0 10px;font-size:1.23rem;letter-spacing:-.02em}
h3 {margin:12px 0 6px;font-size:1rem}
p {margin:7px 0}
.subtitle,small,.source,.muted {color:var(--sub)}
small,.source {display:block;line-height:1.45}
.card,section {min-width:0;padding:21px;border:1px solid var(--line);border-radius:14px;background:var(--paper)}
.stack {display:grid;gap:16px}
.columns {display:grid;grid-template-columns:minmax(0,1.45fr) minmax(0,1fr);gap:16px;align-items:start}
.compute {display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:0 0 16px}
.tile {border:1px solid var(--line);background:var(--paper);border-radius:12px;padding:13px 15px}
.tile b {display:block;font-size:1.35rem;line-height:1.2}
.tile small {margin-bottom:4px}
.primary, .button {display:inline-block;font-weight:700;border-radius:8px;padding:8px 12px;
   text-decoration:none;border:1px solid var(--pine);color:var(--pine);background:#fff}
a.primary,button.primary {background:var(--pine);color:#fff}
button {cursor:pointer}
button:hover,.button:hover,.primary:hover {filter:brightness(.94)}
button:disabled {opacity:.5;cursor:default}
.notice {background:#e8f3e9;border-radius:8px;padding:10px 12px;margin:0 0 16px}
.notice.error {background:#f9ebe0;color:var(--warn)}
.verdict,.tag {font-weight:700;padding:4px 8px;background:#e8f3e9;color:#23523d;border-radius:6px;
   display:inline-block;overflow-wrap:anywhere}
.verdict.fail,.tag.wait {background:#f9eedc;color:#784711}
label {display:block;font-weight:650}
input,select,button,textarea {font:inherit;min-width:0}
input,select,textarea {border:1px solid #a7b9af;border-radius:8px;padding:8px 10px;background:#fff;
  color:var(--ink);width:100%;margin:3px 0 8px}
textarea {min-height:95px;resize:vertical}
button {border:1px solid var(--pine);background:#fff;color:var(--pine);border-radius:8px;padding:7px 10px;font-weight:700}
input[type=radio],input[type=checkbox] {width:auto;accent-color:var(--pine);margin-right:7px}
.actions,.facts {display:flex;gap:8px;flex-wrap:wrap;margin:10px 0 0;align-items:center}
.search {display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:12px}
.search input:not([type=hidden]) {flex:1 1 220px;margin:0}
.runpick {display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:8px}
.runpick select {margin:0}
.metrics,.limits {display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px 14px}
.candidate {background:#f4f7f4;padding:13px;border-radius:9px;margin:10px 0;overflow-wrap:anywhere}
.facts {gap:6px 20px;font-variant-numeric:tabular-nums}
.source-list {max-height:325px;overflow:auto;overflow-wrap:anywhere}
.source-list article {border-top:1px solid var(--line);padding:10px 0}
.diagnosis {border-left:3px solid #b56a3a;padding-left:10px;color:#653c2b;overflow-wrap:anywhere}
dl {display:grid;grid-template-columns:max-content minmax(0,1fr);gap:5px 13px}
dt {font-weight:650} dd {margin:0;overflow-wrap:anywhere}
summary {cursor:pointer;font-weight:650} details {margin:10px 0}
pre {background:#edf2ee;border-radius:8px;padding:10px;white-space:pre-wrap;overflow-wrap:anywhere;max-height:280px;overflow:auto}
.download {display:inline-block;font-weight:700;margin:7px 12px 0 0}
.table {overflow:auto;margin-top:8px}
table {width:100%;border-collapse:collapse;text-align:left;font-variant-numeric:tabular-nums}
th,td {border-bottom:1px solid var(--line);padding:8px 10px;vertical-align:top}
th {color:var(--sub);font-size:.86rem;white-space:nowrap}
td:first-child,td:last-child {overflow-wrap:anywhere}
.transcript {display:grid;gap:12px;max-height:470px;overflow:auto;padding:3px}
.bubble {border:1px solid var(--line);padding:12px 15px;border-radius:11px;max-width:min(680px,94%);background:#f5f8f5}
.bubble.operator {justify-self:end;background:#eaf3d9}
.bubble p {white-space:pre-wrap;overflow-wrap:anywhere;margin:3px 0 0}
.composer,.mission-thread {margin-top:14px}
.mission-thread {border-top:1px solid var(--line);padding-top:12px}
.mission-thread .operator {margin:8px 0 8px auto}
[hidden] {display:none!important}
.phase-list {list-style:none;padding:0;margin:0;display:grid;gap:6px}
.phase-list li {display:flex;justify-content:space-between;align-items:center;gap:10px;
  border-bottom:1px solid var(--line);padding:8px 0}
.section-head {display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.section-head h2 {margin:0}
@media(max-width:900px) {.layout {grid-template-columns:178px minmax(0,1fr)} .columns {grid-template-columns:1fr}}
@media(max-width:650px) {
  .layout {display:block}
  .sidebar {padding:12px 16px;gap:10px}
  .sidebar nav {display:flex;overflow-x:auto;gap:4px}
  .sidebar nav a {flex:0 0 auto;padding:6px 8px;font-size:.88rem}
  .sidebar-foot {display:none}
  main {padding-top:21px} section,.card {padding:15px}
}
"""


def view_url(view, run=None):
    params = {"view": view}
    if run:
        params["run"] = run
    return "/?" + urlencode(params)


def utc_time(timestamp):
    if timestamp is None:
        return "—"
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%d %b · %H:%M UTC")


def number(value, unit="", digits=2):
    return f"{value:.{digits}f}{unit}" if isinstance(value, (int, float)) else "—"


def compute_cards(health):
    tiles = [
        ("CPU in use", number(health.get("cpu_cores_used"), " cores")),
        ("Memory in use", number((health["memory_bytes"] / 1024**3) if health.get("memory_bytes") is not None else None, " GiB")),
        ("Worker limit", number(health.get("cpu_limit_cores"), " core", 0)),
        ("Last heartbeat", utc_time(health.get("observed_at"))),
    ]
    return '<div class="compute">' + "".join(
        f'<div class="tile"><small>{label}</small><b>{escape(value)}</b></div>' for label, value in tiles
    ) + "</div>"


def layout(view, body, health, *, run=None, subtitle="", notice="", refresh=False, live_feed=False):
    view = view if view in VIEWS else "overview"
    nav = "".join(
        f'<a href="{escape(view_url(key, run))}"'
        f'{" aria-current=\"page\"" if key == view else ""}>{label}</a>'
        for key, label in VIEWS.items()
    )
    state = health.get("state")
    live = state == "running"
    status = {
        "running": "Campaign running" if health.get("campaign_running") else "Worker online",
        "stopped": "Worker offline",
        "stale": "Worker heartbeat delayed",
    }.get(state, "Worker status unavailable")
    refresher = '<meta http-equiv="refresh" content="10">' if refresh else ""
    script = '<script src="/lab-live.js" defer></script>' if live_feed else ""
    desc = f'<p class="subtitle">{escape(subtitle)}</p>' if subtitle else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{VIEWS[view]} · HelioLoop</title>{refresher}<style>{STYLE}</style>{script}</head>
<body><a class="skip" href="#main">Skip to content</a><div class="layout">
<aside class="sidebar"><a class="brand" href="/"><span class="brand-mark" aria-hidden="true"></span>HelioLoop</a>
<nav aria-label="Lab workspace">{nav}</nav><span class="sidebar-foot">Photovoltaics research lab</span></aside>
<div class="stage"><div class="topline"><span>Solar cell research</span>
<span class="status{' live' if live else ''}">{status}</span></div>
<main id="main"><div class="page-head"><div><h1>{VIEWS[view]}</h1>{desc}</div></div>
{notice}{body}</main></div></div></body></html>"""


def offline_page(view, health):
    window = "The scheduled Modal worker runs from 00:00 to 09:00 UTC (05:30 to 14:30 IST)."
    campaign = escape(str(health.get("campaign") or "No saved campaign"))
    details = (
        '<section><h2>Research worker unavailable</h2>'
        '<p>Chat, protocol review and research runs are available while the worker is online.</p>'
        f'<p>{window}</p><dl><dt>Last campaign</dt><dd>{campaign}</dd></dl>'
        '<a class="button" href="/status">View worker status</a></section>'
    )
    return layout(view, compute_cards(health) + details, health, subtitle="Last recorded worker status")

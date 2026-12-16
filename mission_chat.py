"""Operator-visible messages generated from committed research events."""

import json
import sqlite3
from contextlib import closing

from lab_ui import number


EVENTS = {
    "discovery_call": "Literature",
    "discovery_result": "Literature",
    "discovery_error": "Literature",
    "protocol_proposal": "Evidence check",
    "agent_review": "Evidence check",
    "next_protocol_lock": "Protocol",
    "tool_call": "Research agent",
    "tool_error": "Research agent",
    "critic": "Critic",
    "investigation": "Research agent",
    "diagnostic": "Diagnostics",
    "comparison_result": "Literature",
    "mission_status": "Mission result",
    "run_status": "Mission result",
}

NAMES = {"solcore": "Solcore", "helioloop_device": "HelioLoop Device", "crossref_doi": "Crossref DOI lookup",
         "datasets": "public datasets", "web": "web sources", "library": "the lab reference library"}


def event_message(kind, row, folder):
    tool = row.get("tool", "")
    name = NAMES.get(tool, tool.replace("_", " "))
    if kind == "discovery_call":
        return f"Searching {name}."
    if kind in {"discovery_result", "discovery_error"}:
        if kind == "discovery_error":
            return f"A source returned {row.get('error_type', 'an error')}. The other searches continue."
        out = row["output"]
        return (f"{out.get('provider', 'Source')}: {len(out.get('papers', []))} publications, "
                f"{len(out.get('devices', []))} device datasets.")
    if kind == "protocol_proposal":
        candidates = row["candidates"]
        return (f"Checking {len(candidates)} reference candidates against the topic, requested target "
                "and required simulation inputs.")
    if kind == "agent_review":
        draft = row["draft"]
        return f"Selected DOI {draft['source_doi']} with validated inputs and a {draft['target_pct']:g}% PCE target."
    if kind == "next_protocol_lock":
        return "Protocol locked. The solvers will first attempt to reproduce the published baseline."
    if kind == "tool_call":
        design = row.get("args", {}).get("case")
        return f"Running {name}" + (f" for {design}." if design is not None else ".")
    if kind == "tool_error":
        return f"{name} returned {row.get('error_type', 'an error')}. Checking recovery options."
    if kind == "critic":
        if row.get("accepted_designs"):
            return "A design passed both solver thresholds. Checking the saved results and literature before reporting it."
        if row.get("reference_validated"):
            return "Published baseline reproduced within the locked tolerances. Screening admissible designs."
        return "Checking the solver results against the baseline and error tolerances."
    if kind == "investigation":
        return "Next step: " + row.get("next_step", "").replace("_", " ") + "."
    if kind == "diagnostic":
        return "Checked " + row.get("check", "the recorded discrepancy") + "."
    if kind == "comparison_result":
        return "Recorded a literature comparison for the calculated result."
    if kind == "mission_status":
        return row["message"]
    if kind == "run_status":
        status = row["status"]
        if status == "TARGET_MET":
            if not ((folder / "archive.json").is_file() and (folder / "finding.md").is_file()):
                return "Both solvers met the target. The independently checked evidence package is being prepared."
            design = row["accepted_designs"][0]
            selected = [r for r in row["measurements"] if r.get("case", r.get("rs")) == design]
            scores = ", ".join(f"{NAMES.get(r['engine'], r['engine'])} {number(r['pce_pct'], '%', 3)}"
                               for r in selected)
            return f"Verified simulated target met. {scores}. Experimental performance remains unverified."
        return row.get("message") or f"Mission finished with status {status.replace('_', ' ').lower()}."
    return ""


def thread(folder, active):
    if not folder:
        return None
    path = folder / "journal.sqlite3"
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = db.execute("SELECT payload FROM events WHERE kind='topic' ORDER BY n LIMIT 1").fetchone()
        if not row:
            return None
        topic = json.loads(row[0])
        goal = topic.get("mission")
        if not goal:
            return None
        placeholders = ",".join("?" for _ in EVENTS)
        rows = db.execute(f"SELECT n, utc, kind, payload FROM events WHERE kind IN ({placeholders}) "
                          "ORDER BY n DESC LIMIT 44", tuple(EVENTS)).fetchall()
    messages = []
    for n, utc, kind, payload in reversed(rows):
        message = event_message(kind, json.loads(payload), folder)
        if message:
            messages.append({"speaker": EVENTS[kind], "text": message, "event": n, "utc": utc})
    last = rows[0] if rows else None
    status = "Running" if active else "Saved"
    if last and last[2] in {"run_status", "mission_status"}:
        status = json.loads(last[3])["status"].replace("_", " ").title()
        if status == "Target Met" and not ((folder / "archive.json").is_file() and (folder / "finding.md").is_file()):
            status = "Verifying evidence" if active else "Evidence export pending"
        elif status == "Blocked" and not active:
            status = "Blocked"
    return {"question": topic["question"], "target_pct": goal["target_pct"], "messages": messages,
            "status": status, "active": active, "finding": (folder / "finding.md").is_file(),
            "archive": (folder / "archive.json").is_file()}


LIVE_SCRIPT = r"""
(() => {
  const feed = document.querySelector("[data-mission-feed]");
  if (!feed) return;
  const messages = feed.querySelector("[data-mission-messages]");
  const status = feed.querySelector("[data-mission-status]");
  const question = feed.querySelector("[data-mission-question]");
  const target = feed.querySelector("[data-mission-target]");
  const finding = feed.querySelector("[data-mission-finding]");
  const archive = feed.querySelector("[data-mission-archive]");
  let previous = "";
  let finished = false;
  async function refresh() {
    try {
      const url = new URL("/mission-feed", location.origin);
      url.searchParams.set("run", feed.dataset.missionFeed);
      const response = await fetch(url, { cache: "no-store", credentials: "same-origin" });
      if (!response.ok) throw new Error("Mission feed unavailable");
      const payload = await response.json();
      if (!payload) {
        status.textContent = "Waiting for the research journal";
        return;
      }
      status.textContent = payload.status;
      question.textContent = payload.question;
      target.textContent = payload.target_pct + "% PCE";
      finished = !payload.active && ["Target Met", "Search Exhausted", "Reproduction Failed",
        "Evidence Gap", "Outside Model Scope", "Blocked", "Interrupted"].includes(payload.status);
      finding.hidden = !payload.finding;
      archive.hidden = !payload.archive;
      const key = JSON.stringify(payload.messages);
      if (key !== previous) {
        const atEnd = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 45;
        const updated = document.createDocumentFragment();
        for (const item of payload.messages) {
          const bubble = document.createElement("article");
          const speaker = document.createElement("strong");
          const text = document.createElement("p");
          bubble.className = "bubble";
          speaker.textContent = item.speaker + " · #" + item.event;
          text.textContent = item.text;
          bubble.append(speaker, text);
          updated.append(bubble);
        }
        messages.replaceChildren(updated);
        if (atEnd) messages.scrollTop = messages.scrollHeight;
        previous = key;
      }
    } catch {
      status.textContent = "Connection interrupted. Retrying…";
    }
  }
  refresh();
  setInterval(() => { if (!finished && !document.hidden) refresh(); }, 6000);
})();
"""

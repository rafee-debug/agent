"""Package a completed single-junction campaign without changing its run directory."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

from .export_figures import figures
from .export_tables import export_tables
from .journal import SINGLE_REPLAY_REVISIONS, Journal, canonical, historical_snapshot
from .next_protocol import load_next_protocol
from .physics import ROOT, digest
from .studies import load_study


def copy_run(source, dest):
    """Only carry over journaled evidence. Ignore stale exports and unrelated files."""
    dest.mkdir()
    db = source / "journal.sqlite3"
    if not all((source / f).resolve().is_relative_to(source) for f in (db.name, "result.json")):
        raise ValueError("Journal and result must be inside the run directory")
    if (source / "journal.sqlite3-wal").exists():
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(dest / db.name)) as dst:
            src.backup(dst)
    else:
        shutil.copyfile(db, dest / db.name)
    shutil.copyfile(source / "result.json", dest / "result.json")
    journal = Journal(dest)
    with closing(journal.db):
        events = list(journal.events())
        if not events or events[-1][2] != "run_status" or events[-1][3].get("status") != "TARGET_MET":
            raise ValueError("Archive requires a completed TARGET_MET campaign")
        if not any(kind == "campaign" for _, _, kind, *_ in events):
            raise ValueError("Missing campaign record")
        for _, _, kind, row, *_ in events:
            if kind == "tool_result" and "curve" in row["output"]:
                if row["output"]["curve"] not in row["files"]:
                    raise ValueError("Curve missing from journal file hashes")
            for name in row.get("files", {}):
                rel = Path(name)
                if (not rel.parts or rel.parts[0] not in {"calls", "http", "inputs"}
                        or rel.as_posix() != name or ".." in rel.parts
                        or not (source / rel).resolve().is_relative_to(source)):
                    raise ValueError(f"Invalid journal path: {name}")
                (dest / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / rel, dest / rel)
        journal.verify()
        protocol = load_next_protocol(journal, load_study(journal))
    return events, protocol


def stage_code(root, events, current):
    # A run cannot supply code or select an arbitrary Git revision to execute.
    manifests = [row["inputs"] for _, _, kind, row, *_ in events if kind == "manifest"]
    if len(manifests) != 1:
        raise ValueError("Expected exactly one implementation manifest")
    recorded = manifests[0]
    if recorded == current:
        for name in [*current, "requirements.lock"]:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, root / name)
    elif recorded.get("pvagent/__main__.py") in SINGLE_REPLAY_REVISIONS:
        historical_snapshot(root, "single", SINGLE_REPLAY_REVISIONS[recorded["pvagent/__main__.py"]])
    else:
        raise ValueError("No matching implementation for this campaign")


def replay(root, *args):
    env = os.environ.copy()
    for name in ("PYTHONPATH", "IFM_API_KEY", "IFM_API_KEYS", "LLM_API_KEY", "HELIOLOOP_VAULT_KEY"):
        env.pop(name, None)
    process = subprocess.run([sys.executable, "-B", *args], cwd=root, env=env,
                             capture_output=True, text=True)
    if process.returncode:
        raise ValueError(f"Replay failed: {process.stderr.strip()}")
    return json.loads(process.stdout)


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def build(source, root, current):
    evidence = root / "evidence"
    events, protocol = copy_run(source, evidence)
    stage_code(root, events, current)
    report = replay(root, "-m", "pvagent", "verify", "--run-dir", "evidence")
    if not report["verified"] or report["status"] != "TARGET_MET" or not report["accepted_designs"]:
        raise ValueError("No critic-accepted design")
    (evidence / ".run.lock").unlink(missing_ok=True)
    save(evidence / "verification.json", report)
    if "reviewed_topic" in protocol:
        from .finding import finding
        (root/"finding.md").write_text(finding(events, protocol), encoding="utf-8")
    with (evidence / "events.jsonl").open("w", encoding="utf-8", newline="\n") as stream:
        for n, utc, kind, body, prior, sha in events:
            print(canonical(dict(n=n, utc=utc, kind=kind, payload=body, prior=prior, sha=sha)), file=stream)
    runs = export_tables(evidence, events, protocol)
    figures(evidence, runs, protocol["target"]["value"])
    save(evidence / "provenance.json", dict(
        journal_head=report["journal_head"], events=len(events), first_event_utc=events[0][1],
        last_event_utc=events[-1][1], source_doi=protocol["source_doi"],
        campaign=next(row for _, _, k, row, *_ in events if k == "campaign"),
        target_pct=protocol["target"]["value"], termination=report["status"],
        accepted_designs=report["accepted_designs"], simulation_calls=len(runs),
        curve_samples=sum(r["samples"] for r in runs)))
    shutil.copyfile(Path(__file__).with_name("verify_export.py"), root / "verify_export.py")
    (root / "README.md").write_text(
        "# HelioLoop campaign archive\n\n"
        "From this directory, run `python -I -S verify_export.py` with Python 3.12 for the offline audit. "
        "Compare the printed journal head with the original run. With the dependencies in "
        "`requirements.lock`, also run `python -B -m pvagent verify --run-dir evidence`.\n\n"
        "See [the decision](evidence/result.json), [journal](evidence/events.jsonl), "
        "[tables](evidence/tables/) and [figures](evidence/figures/). Call numbers are event IDs. "
        "Blank cells indicate unavailable values. Power is sampled in mW/cm².\n", encoding="utf-8")
    files = sorted(p for p in root.rglob("*") if p.is_file())
    (root / "SHA256SUMS").write_text(
        "".join(f"{digest(p)}  {p.relative_to(root).as_posix()}\n" for p in files),
        encoding="utf-8", newline="\n")
    return replay(root, "-I", "-S", "verify_export.py")


def archive(source, output, current):
    source = source.resolve()
    output = (output or source.with_name(source.name + ".zip")).resolve()
    if output.is_relative_to(source) or output.exists():
        raise ValueError("Choose a new output path outside the run directory")
    with tempfile.TemporaryDirectory(prefix="pvarchive_") as tmp:
        root = Path(tmp) / "bundle"
        root.mkdir()
        audit = build(source, root, current)
        package = Path(tmp) / "campaign.zip"
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(root))
        output.parent.mkdir(parents=True, exist_ok=True)
        with package.open("rb") as src, output.open("xb") as stream:
            try:
                shutil.copyfileobj(src, stream)
                stream.flush()
            except OSError:
                stream.close()
                output.unlink()
                raise
    return {**audit, "archive": str(output), "sha256": digest(output)}

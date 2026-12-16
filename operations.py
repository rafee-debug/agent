"""Durable single-writer operation and cgroup measurements for the scheduled lab."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile
import time


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(path)


class Vault:
    """Only ciphertext goes into checkpoints. Without a vault key, edits are session-only."""
    def __init__(self, path, key):
        self.path = path
        self.cipher = None
        if key:
            from cryptography.fernet import Fernet
            self.cipher = Fernet(key.encode())
        elif path.exists():
            raise RuntimeError("Missing HELIOLOOP_VAULT_KEY for the existing credential store")

    def load(self, default):
        if self.path.exists():
            return json.loads(self.cipher.decrypt(self.path.read_bytes()))
        return default

    def save(self, keys):
        if self.cipher:
            atomic(self.path, self.cipher.encrypt(json.dumps(keys).encode()))


def checkpoint(runs, storage):
    """Back up SQLite on local disk. Publish a single complete generation by rename."""
    runs.mkdir(exist_ok=True, parents=True)
    path = storage / "runs.tar"
    temp = storage / "runs.tar.new"
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(temp, "w") as bundle:
        # Back up all databases first. Any files referenced by these commits already exist.
        snapshots = {}
        for item in runs.glob("*/journal.sqlite3"):
            if item.is_symlink() or item.parent.is_symlink():
                continue
            source = Path(scratch) / (item.parent.name + ".db")
            with closing(sqlite3.connect(item.as_uri() + "?mode=ro", uri=True)) as db, \
                    closing(sqlite3.connect(source)) as copy:
                db.backup(copy)
            snapshots[item] = source
        for item in sorted(runs.rglob("*")):
            if item.is_symlink() or not item.is_file() or item.name.endswith(
                    (".lock", ".tmp", ".sqlite3-journal", ".sqlite3-shm", ".sqlite3-wal")):
                continue
            if item.name == "journal.sqlite3" and item not in snapshots:
                continue
            source = snapshots.get(item, item)
            bundle.add(source, arcname=item.relative_to(runs), recursive=False)
    temp.replace(path)


def restore(runs, storage):
    path = storage / "runs.tar"
    if path.exists():
        if runs.exists() and any(runs.iterdir()):
            raise RuntimeError("Restore requires an empty local runs directory")
        with tarfile.open(path) as bundle:
            bundle.extractall(runs, filter="data")


def counter(path):
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


class Meter:
    def __init__(self, cgroup=Path("/sys/fs/cgroup")):
        self.root = cgroup
        self.start = time.time()
        self.previous = None

    def sample(self, app):
        now = time.time()
        stat = {}
        try:
            stat = {k: int(v) for k, v in (line.split() for line in (self.root/"cpu.stat").read_text().splitlines())}
        except (OSError, ValueError):
            pass
        try:
            quota, period = (self.root/"cpu.max").read_text().split()
            cpus = int(quota)/int(period)
        except (OSError, ValueError):
            cpus = None
        used = stat.get("usage_usec")
        cores = None
        if used is not None:
            if self.previous and now > self.previous[0]:
                cores = round((used-self.previous[1])/1e6/(now-self.previous[0]), 4)
            self.previous = now, used
        code = app.process.poll() if app.process else None
        running = app.process is not None and code is None
        disk = shutil.disk_usage(app.root)
        return dict(state="running", observed_at=now, started_at=self.start,
                    uptime_seconds=round(now-self.start), cpu_cores_used=cores,
                    cpu_limit_cores=cpus, cpu_time_us=used, cpu_throttled_us=stat.get("throttled_usec"),
                    memory_bytes=counter(self.root/"memory.current"), memory_limit_bytes=counter(self.root/"memory.max"),
                    memory_peak_bytes=counter(self.root/"memory.peak"), disk_free_bytes=disk.free,
                    disk_total_bytes=disk.total, campaign_running=running,
                    child_pid=app.process.pid if running else None, last_child_exit=code if isinstance(code, int) else None,
                    campaign=app.run.name if app.run else None, credentials=len(app.keys))


def heartbeat_status(record, now):
    if not record:
        return {"state": "unknown", "observed_at": None}
    status = dict(record["status"])
    if status["state"] == "running" and now - status["observed_at"] > 90:
        status.update(state="stale", campaign_running=None, child_pid=None)
    return status


def resume(app):
    """Only continue the submitted job, never infer approval from the directory name."""
    from dashboard import recorded_run
    path = app.draft_file.with_name("current.json")
    if not path.exists():
        return
    job = json.loads(path.read_bytes())
    name = job["folder"]
    if Path(name).name != name or not name.startswith("topic-"):
        raise ValueError("Invalid submitted run")
    folder = app.root / "runs" / name
    app.run = folder
    last, verdict = recorded_run(folder)
    if job["command"] == "mission":
        if last and last["kind"] == "mission_status":
            return
        if last and last["kind"] == "run_status" and verdict.get("status") != "BLOCKED":
            if (folder / "finding.md").exists() and (verdict.get("status") != "TARGET_MET" or
                                                     (folder / "archive.json").exists()):
                return
        app.start(folder, "mission", *job["extra"])
        return
    if last and last["kind"] == "protocol_proposal":
        return
    if job["command"] == "discover":
        app.start(folder, "discover", *job["extra"])
    elif job["command"] == "run" and app.keys:
        if last and last["kind"] == "run_status" and verdict.get("status") != "BLOCKED":
            if verdict.get("status") != "TARGET_MET" or (folder/"archive.json").exists():
                return
        app.start(folder, "run")


def activity(folder):
    """Return a small, read-only view of committed work, excluding queries and credentials."""
    path = folder/"journal.sqlite3"
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        def last(*kinds):
            fields = ",".join("?" for k in kinds)
            row = db.execute(f"SELECT n,utc,kind,payload FROM events WHERE kind IN ({fields}) ORDER BY n DESC LIMIT 1",
                             kinds).fetchone()
            if not row:
                return None
            n, utc, event, data = row
            data = json.loads(data)
            result = dict(event=n, utc=utc, kind=event)
            for field in ("agent", "role", "tool", "status", "next_step", "slot", "error_type",
                          "reference_validated", "accepted_designs"):
                if field in data:
                    result[field] = data[field]
            return result
        counts = dict(db.execute("SELECT kind, count(*) FROM events GROUP BY kind"))
        return dict(activity=last("discovery_call", "protocol_proposal", "comparison_request",
                                  "decision", "tool_call", "tool_result", "tool_error", "planner_error",
                                  "investigation", "diagnostic", "critic", "run_status"),
                    event_counts=counts, last_critic=last("critic"),
                    last_unavailable_slot=last("credential_unavailable"))

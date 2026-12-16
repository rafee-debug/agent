"""Append-only action journal with recoverable checkpoints and content hashes."""
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import zipfile
import json
import sqlite3
from contextlib import closing
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from .physics import ROOT, digest

# Last single-junction implementation before the archive command.
DEVICE_CLI = "161bc1d0eb453e8fd8824c6731da5f9d61bcf94ea1ee4bcd9fd5f80a2b82f3da"
DEVICE_REVISION = "d41d00c016158608c15271cf3d5d3e642ef884ed"
WINDOWS_TANDEM_LOCK = "b4427268d7ddc0331dbf4a44620e86df56ccb043cccf7a6e8150a8b6774afdad"
SINGLE_REPLAY_REVISIONS = {
    "b683d419904bf020e870b72734acd46c8fb1c7f4cb366917dceeb9b83f162171":
        "90332114db3c9b34af69de2689f7d728c94812c7",
    "9a3326764901b54888d24b6df32e52be8c9279a215d478cda4c5c810096e1cf9":
        "b9c0287fdd835db679b45f27dfaf1e4b2eb63258",
    "dafe2f6455d5d80abcec4fda4282b4903fd188bd16c901ea944c9ebdb1710882":
        "00ac462f3d5032b6f358e5e2e60df275c2d477eb",
    "0ec1c42c576a5285bd9ab8f0e0cd751580ec969164ab51d62d035e48c61d2190":
        "bb4987d3f2764050e3c371482e318a37d10b336b",
    "18c3bbf733c0b96941b980b181cd13eb0981b876f1d1cef374e28e6292fc328d":
        "b6f355182263a63bf79c654a04eb772c0e409e36",
    DEVICE_CLI: DEVICE_REVISION,
    "be46f36b9910aaec9014f73df7d2568e23cfcb70ff66e297abc107f7bbc97cda":
        "6bc7f904f84785ebcb8bfde9ac09d77f82b47b23",
}


def canonical(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


class Journal:
    def __init__(self, folder, *, on_event=None):
        self.on_event = on_event
        self.root = Path(folder).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / "journal.sqlite3")
        self.db.execute("CREATE TABLE IF NOT EXISTS events (n INTEGER PRIMARY KEY, utc TEXT, kind TEXT, payload TEXT, prior TEXT, sha TEXT)")
        self.db.commit()

    def log(self, kind, payload):
        utc = datetime.now(timezone.utc).isoformat()
        row = self.db.execute("SELECT n,sha FROM events ORDER BY n DESC LIMIT 1").fetchone()
        n, prior = (row[0]+1, row[1]) if row else (1, "0"*64)
        sha = hashlib.sha256(canonical([n, utc, kind, payload, prior]).encode()).hexdigest()
        with self.db:
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,?,?)",
                            (n, utc, kind, canonical(payload), prior, sha))
        if self.on_event:
            self.on_event(n, kind, payload)
        return n

    def events(self, *, after=0):
        for n, utc, kind, body, prior, sha in self.db.execute(
                "SELECT * FROM events WHERE n > ? ORDER BY n", (after,)):
            yield n, utc, kind, json.loads(body), prior, sha

    def records(self, *kinds, after=0):
        """Read fresh, committed messages without loading unrelated HTTP and critic payloads."""
        marks = ",".join("?" for _ in kinds)
        sql = f"SELECT n,kind,payload FROM events WHERE n>? AND kind IN ({marks}) ORDER BY n"
        for n, kind, payload in self.db.execute(sql, (after, *kinds)):
            yield n, kind, json.loads(payload)

    def latest(self, *kinds):
        sql = "SELECT n,kind,payload FROM events"
        if kinds:
            sql += " WHERE kind IN (" + ",".join("?" for _ in kinds) + ")"
        row = self.db.execute(sql + " ORDER BY n DESC LIMIT 1", kinds).fetchone()
        return (row[0], row[1], json.loads(row[2])) if row else (0, None, {})

    def verify(self):
        prior = "0"*64
        for expected, row in enumerate(self.events(), start=1):
            n, utc, kind, body, prev, sha = row
            actual = hashlib.sha256(canonical([n, utc, kind, body, prev]).encode()).hexdigest()
            if n != expected or prev != prior or actual != sha:
                raise ValueError(f"Journal verification failed at event {n}")
            for name, saved in body.get("files", {}).items():
                path = (self.root / name).resolve()
                if not path.is_relative_to(self.root) or digest(path) != saved:
                    raise ValueError(f"Evidence verification failed: {name}")
            prior = sha
        return prior

    def hashes(self, paths):
        return {p.relative_to(self.root).as_posix(): digest(p) for p in paths if p.is_file()}

    def http(self, method, url, *, params=None, json=None, headers=None, timeout=35, credentials=()):
        # Never archive credentials, even when a provider echoes its request headers.
        token = (headers or {}).get("Authorization", "").removeprefix("Bearer ")
        send = {"method": method, "url": url, "params": params, "body": json}
        for attempt in range(2):
            n = self.log("http_request", {**send, "attempt": attempt+1})
            try:
                r = requests.request(method, url, params=params, json=json, headers=headers,
                                     timeout=timeout)
            except requests.RequestException as exc:
                self.log("http_error", {"request": n, "error": type(exc).__name__ if token else str(exc)})
                if credentials or attempt or "export.arxiv.org" in url:
                    raise
                time.sleep(1)
                continue
            protected = credentials or ((token,) if token else ())
            if any(key.encode() in r.content or key in r.headers.get("Content-Type", "") for key in protected):
                self.log("http_error", {"request": n, "error": "credential_echo"})
                raise ValueError("Endpoint returned a credential. Response discarded.")
            folder = self.root / "http"
            folder.mkdir(exist_ok=True)
            path = folder / f"{n:04}.body"
            path.write_bytes(r.content)
            self.log("http_response", {"request": n, "status": r.status_code,
                     "content_type": r.headers.get("Content-Type"), "files": self.hashes([path])})
            if r.status_code in {429, 502, 503, 504} and not attempt and not credentials:
                delay = r.headers.get("Retry-After", "2")
                time.sleep(min(15, int(delay)) if delay.isdigit() else 2)
                continue
            r.raise_for_status()
            return r
        raise RuntimeError("HTTP attempts exhausted")


def historical_snapshot(destination, version, revision):
    """Stage a trusted repository revision for replay or export."""
    paths = ["pvagent", "protocol", "requirements.lock",
             "reference" if version == "single" else "tandem-reference"]
    if version == "v1b":
        paths.append("tandem-reference-v1b")
    if revision in {"d197fc493968705d29244405b297368726416938",
                    "2e2fe411b03d45a3d998d5c728176eeb2e5d63df"}:
        paths.append("device_simulator/helioloop_device")
    if revision in SINGLE_REPLAY_REVISIONS.values():
        paths.extend(["device_simulator/helioloop_device", "device_simulator/examples/cds-cdte.json",
                      "device_simulator/validation/data/perovskite/project.json",
                      "device_simulator/validation/data/saygili-short-circuit.json"])
    snapshot = subprocess.run(["git", "archive", "--format=zip", revision, *paths],
                              cwd=ROOT, capture_output=True)
    if snapshot.returncode:
        raise ValueError(f"Historical {version} replay requires Git and commit {revision}")
    with zipfile.ZipFile(io.BytesIO(snapshot.stdout)) as archive:
        archive.extractall(destination)


def verify_historical(run_dir, version, revision):
    """Use the published verifier and its original byte-pinned dependencies."""
    module = "pvagent" if version == "single" else "pvagent.two_terminal"
    with tempfile.TemporaryDirectory(prefix="helioloop_replay_") as tmp:
        historical_snapshot(tmp, version, revision)
        if version != "single":
            # Windows tandem runs recorded the byte hash of the CRLF checkout.
            # Recreate those pinned bytes in the temporary verifier checkout.
            with closing(sqlite3.connect((run_dir / "journal.sqlite3").resolve().as_uri() + "?mode=ro", uri=True)) as db:
                body = db.execute("SELECT payload FROM events WHERE kind='manifest' ORDER BY n LIMIT 1").fetchone()
            if body and json.loads(body[0])["inputs"]["requirements.lock"] == WINDOWS_TANDEM_LOCK:
                lock = Path(tmp) / "requirements.lock"
                raw = lock.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                if hashlib.sha256(raw).hexdigest() == WINDOWS_TANDEM_LOCK:
                    lock.write_bytes(raw)
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        return subprocess.run([sys.executable, "-B", "-m", module, "verify",
                               "--run-dir", str(run_dir.resolve())], cwd=tmp, env=env).returncode

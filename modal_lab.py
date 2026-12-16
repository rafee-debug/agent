"""Deploy with modal deploy modal_lab.py. No local secrets are packaged."""
from pathlib import Path
import os
import secrets
import time

import modal

app = modal.App("helioloop")
storage = modal.Volume.from_name("helioloop-runs", create_if_missing=True)
registry = modal.Dict.from_name("helioloop-live", create_if_missing=True)
gateway_secret = modal.Secret.from_name("helioloop-login", required_keys=["HELIOLOOP_PASSWORD"])
worker_secret = modal.Secret.from_name("helioloop-worker", required_keys=["HELIOLOOP_VAULT_KEY"])
base = modal.Image.debian_slim(python_version="3.12")
front = base
for name in ("gateway.py", "operations.py", "lab_ui.py"):
    front = front.add_local_file(name, "/root/" + name)
image = (base.apt_install("libgomp1").pip_install_from_requirements("requirements.lock")
         .pip_install("cryptography==51.0.1").env({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1",
                                                 "MPLBACKEND": "Agg", "PYTHONDONTWRITEBYTECODE": "1"}))
for name in ("pvagent", "reference", "protocol", "device_simulator"):
    image = image.add_local_dir(name, "/root/" + name, ignore=["**/__pycache__/**", "**/*.pyc",
                                                              "**/.pytest_cache/**", "**/*.egg-info/**",
                                                              "**/dist/**", "**/build/**"])
for name in ("dashboard.py", "lab_ui.py", "lab_chat.py", "mission_chat.py", "operations.py", "requirements.lock", "PAPER.md"):
    image = image.add_local_file(name, "/root/" + name)


@app.function(image=front, secrets=[gateway_secret], max_containers=1)
@modal.web_server(8080)
def dashboard():
    from gateway import serve
    serve(8080, registry, os.environ["HELIOLOOP_PASSWORD"])


@app.function(image=image, cpu=(1, 1), memory=(8192, 8192), volumes={"/data": storage},
              schedule=modal.Cron("0 0 * * *"), timeout=9*3600+300, max_containers=1,
              secrets=[worker_secret], single_use_containers=True)
def research_day():
    from http.server import HTTPServer
    from dashboard import Dashboard, Handler, ROOT
    from operations import checkpoint, restore, resume

    start = time.time()
    deadline = start - start % 86400 + 9*3600
    if start >= deadline:
        return  # A late retry must not start a second shift.
    disk = Path("/data")
    runs = ROOT / "runs"
    restore(runs, disk)
    key = secrets.token_urlsafe(48)
    lab = Dashboard(tunnel_key=key)
    lab.operational.update(window_end=deadline, schedule="00:00 UTC daily", last_checkpoint=None)
    resume(lab)
    with HTTPServer(("0.0.0.0", 8765), Handler) as server, modal.forward(8765) as tunnel:
        server.app = lab
        server.timeout = 1
        last = 0
        previous = None
        try:
            while time.time() < deadline:
                server.handle_request()
                now = time.time()
                child = (lab.process.pid, lab.process.poll()) if lab.process else None
                changed = lab.operational.pop("dirty", False) or child != previous
                if changed or now-last >= 15:
                    status = lab.health()
                    registry["worker"] = dict(status=status, url=tunnel.url, token=key)
                    previous, last = child, now
                    if changed or (child and child[1] is None and now-(lab.operational["last_checkpoint"] or 0) >= 60):
                        checkpoint(runs, disk)
                        storage.commit()
                        lab.operational["last_checkpoint"] = time.time()
        finally:
            if lab.process and lab.process.poll() is None:
                lab.process.terminate()
                lab.process.wait(timeout=60)
            checkpoint(runs, disk)
            storage.commit()
            registry["worker"] = {"status": {**lab.health(), "state": "stopped", "last_checkpoint": time.time()}}

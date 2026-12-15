import os, runpy, subprocess, tempfile
from getpass import getpass
from pathlib import Path

# Editable settings
RUN_DIR = Path.cwd() / "helioloop-runs" / "saygili"
STUDY = None         # Or a path to your preregistered study JSON
STUDY_SHA256 = None  # Its original SHA-256, required with STUDY
LLM_API_URL = os.getenv("LLM_API_URL", "").strip()
LLM_MODEL_NAME = os.getenv("LLM_MODEL_NAME", "").strip()

REV = "05516dd5b027d3be093335c8cd0cbb1910f2f531"

def run_helioloop():
    url = LLM_API_URL or input("LLM API URL: ").strip()
    model = LLM_MODEL_NAME or input("LLM model name: ").strip()
    env = {k: v for k, v in os.environ.items() if k != "LLM_API_KEY"}
    env["GIT_TERMINAL_PROMPT"] = "0"
    with tempfile.TemporaryDirectory(prefix="helioloop-src-") as tmp:
        repo = Path(tmp) / "agent"
        def git(*args):
            return subprocess.check_output(
                ["git", *args], env=env, stderr=subprocess.PIPE, text=True
            ).strip()

        print("Fetching HelioLoop", REV, flush=True)
        git("clone", "--quiet", "--no-checkout",
            "https://github.com/rafee-debug/agent.git", str(repo))
        git("-C", str(repo), "checkout", "--quiet", "--detach", REV)
        if git("-C", str(repo), "rev-parse", "HEAD") != REV:
            raise RuntimeError("Unexpected source revision")
        launch = runpy.run_path(str(repo / "notebooks" / "runner.py"))["launch"]
        launch(RUN_DIR, STUDY, STUDY_SHA256, url, model,
               os.getenv("LLM_API_KEY", "").strip() or getpass("LLM API key: "))

try:
    run_helioloop()
except KeyboardInterrupt:
    print("Interrupted. Rerun with the same RUN_DIR to resume.")
except subprocess.CalledProcessError:
    print("BLOCKED: Git could not fetch the pinned source. Check internet access.")
except (OSError, RuntimeError, ValueError) as exc:
    print("BLOCKED:", exc)

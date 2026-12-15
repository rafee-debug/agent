import os, runpy, subprocess, tempfile, warnings
from getpass import GetPassWarning, getpass
from pathlib import Path

# Editable settings
RUN_DIR = Path.cwd() / "helioloop-runs" / "saygili-ifm"
STUDY = None         # Or a path to your preregistered study JSON
STUDY_SHA256 = None  # Its original SHA-256, required with STUDY
REV = "c4abe39311a75a8557db08339ce176619765957d"

def ifm_key():
    name = "IFM_API_KEY"
    key = os.getenv(name, "").strip()
    if not key:
        try:
            from google.colab import userdata
            key = (userdata.get(name) or "").strip()
        except Exception:
            pass  # Not Colab, or the secret is unavailable to this notebook.
    if not key:
        try:
            from kaggle_secrets import UserSecretsClient
            key = (UserSecretsClient().get_secret(name) or "").strip()
        except Exception:
            pass  # Never print secret service errors.
    if key:
        return key
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        try:
            return getpass("IFM API key: ").strip()
        except (GetPassWarning, EOFError):
            raise RuntimeError("Masked input unavailable. Attach IFM_API_KEY in Secrets.") from None

def run_helioloop():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("IFM_", "LLM_", "HELIOLOOP_", "MODAL_"))}
    env["GIT_TERMINAL_PROMPT"] = "0"
    with tempfile.TemporaryDirectory(prefix="helioloop-src-") as tmp:
        repo = Path(tmp) / "agent"
        def git(*args):
            return subprocess.check_output(
                ["git", *args], env=env, stderr=subprocess.PIPE, text=True
            ).strip()

        print("Fetching HelioLoop", REV, flush=True)
        git("init", "--quiet", str(repo))
        git("-C", str(repo), "fetch", "--quiet", "--depth=1",
            "https://github.com/rafee-debug/agent.git", REV)
        git("-C", str(repo), "checkout", "--quiet", "--detach", REV)
        if git("-C", str(repo), "rev-parse", "HEAD") != REV:
            raise RuntimeError("Unexpected source revision")
        launch = runpy.run_path(str(repo / "notebooks" / "runner.py"))["launch"]
        launch(RUN_DIR, STUDY, STUDY_SHA256, "https://api.ifm.ai/v1",
               "IFM/K2-Horizon-375B-A23B", ifm_key())

try:
    run_helioloop()
except KeyboardInterrupt:
    print("Interrupted. Rerun with the same RUN_DIR to resume.")
except subprocess.CalledProcessError:
    print("BLOCKED: Git could not fetch the pinned source. Check internet access.")
except (OSError, RuntimeError, ValueError) as exc:
    print("BLOCKED:", exc)

"""Headless entry point. Only the child interpreter imports the campaign dependencies."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = ("LLM_API_URL", "LLM_MODEL_NAME", "LLM_API_KEY")
PREFIX = "helioloop> "


def environment():
    env = os.environ.copy()
    for name in (*SETTINGS, "IFM_API_KEY", "IFM_API_KEYS", "HELIOLOOP_VAULT_KEY", "HELIOLOOP_PASSWORD", "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX"):
        env.pop(name, None)
    env.update(MPLBACKEND="Agg", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PIP_DISABLE_PIP_VERSION_CHECK="1", UV_NO_PROGRESS="1", OPENBLAS_NUM_THREADS="1",
               OMP_NUM_THREADS="1", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false")
    return env


def setup(tmp, env):
    """Create a disposable environment. The kernel's packages are never modified."""
    def install(label, *args):
        print(label, flush=True)
        proc = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True)
        if proc.returncode:
            # Pip and package indexes can include private URLs in diagnostics.
            raise RuntimeError(f"{label} failed (exit {proc.returncode}). Check network access and disk space.")

    tools = tmp / "bootstrap"
    install("Installing isolated environment manager", sys.executable, "-m", "pip", "install",
            "--quiet", "--no-compile", "--no-deps", "--only-binary=:all:", "--target", str(tools),
            "uv==0.13.13")
    uv = tools / "bin/uv"
    interpreter = sys.executable if sys.version_info[:2] == (3, 12) else shutil.which("python3.12")
    venv = tmp / "env"
    install("Preparing Python 3.12", uv, "--no-config", "venv", "--no-project",
            "--python", interpreter or "3.12.16", venv)
    python = venv / "bin/python"
    install("Installing requirements.lock", uv, "--no-config", "pip", "sync", "--strict",
            "--only-binary", ":all:", "--python", python, ROOT / "requirements.lock")
    return python


def launch(run_dir, study, study_sha256, url, model, key):
    """Called by the notebook kernel. Keep the credential out of commands and setup."""
    folder = Path(run_dir).expanduser().resolve()
    key = key.strip()
    if not all((url.strip(), model.strip(), key)):
        raise ValueError("The endpoint, model and API key are required.")
    if (not key.isascii() or not key.isprintable()
            or any(key in str(item) for item in (url, model, folder, study or ""))):
        raise ValueError("Supply a valid API key separately from the endpoint and model.")
    print(f"Campaign directory: {folder}", flush=True)
    args = ["run", "--run-dir", str(folder)]
    if study or study_sha256:
        if not study or not re.fullmatch("[A-Fa-f0-9]{64}", study_sha256 or ""):
            raise ValueError("Supply both a preregistered study path and its 64-digit SHA-256.")
        path = Path(study).expanduser().resolve()
        if hashlib.sha256(path.read_bytes()).hexdigest() != study_sha256.lower():
            raise ValueError("Study SHA-256 differs from preregistration.")
        args.extend(["--study", str(path), "--study-sha256", study_sha256.lower()])
    env = environment()
    with tempfile.TemporaryDirectory(prefix="helioloop-") as directory:
        tmp = Path(directory)
        python = setup(tmp, env)
        env.update(MPLCONFIGDIR=str(tmp / "mpl"), SOLCORE_USER_DATA=str(tmp / "solcore"))
        # Read only structured progress from the child. A notebook does not reliably
        # display inherited subprocess streams, and raw transport errors may be sensitive.
        process = subprocess.Popen([python, "-I", "-B", "-u", str(Path(__file__).resolve()), *args], cwd=ROOT, env=env,
                                   text=True, encoding="utf-8", errors="replace", stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            with process.stdin as stream:
                print(json.dumps([url.strip(), model.strip(), key]), file=stream)
            with process.stdout as stream:
                for line in stream:
                    if line.startswith(PREFIX):
                        print(line[len(PREFIX):].rstrip().replace(key, "[redacted]"), flush=True)
            if process.wait() not in (0, 2):
                raise RuntimeError("Campaign process stopped unexpectedly. The run directory is retained.")
        except BaseException:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait()
            raise


def progress(emit, n, kind, row):
    """Only report committed facts. Never print model text or raw responses."""
    if kind in {"tool_call", "tool_result", "tool_error"}:
        tool, args = row["tool"], row["args"]
        detail = args.get("provider") or args.get("formula") or args.get("doi") or args.get("query", "")
        if "rs" in args:
            detail = f"{args.get('case', '')} {args['rs']} Ω·cm²".strip()
        state = {"tool_call": "started", "tool_error": "failed", "tool_result": "completed"}[kind]
        out = row.get("output", {})
        if "metrics" in out:
            detail += f" · PCE {out['metrics']['pce_pct']:.4f}%"
        elif "papers" in out:
            detail += f" · {len(out['papers'])} papers"
        elif "total" in out:
            detail += f" · {out['total']} matching entries"
        elif "urls" in out:
            detail += f" · {len(out['urls'])} links"
        if kind == "tool_error":
            detail += f" · {row['error'][:300]}"
        emit(f"#{n} {tool} {state}  {detail}")
    elif kind == "critic":
        states = ", ".join(f"{k} {v['status']}" for k, v in row["reproduction"].items())
        emit(f"#{n} critic · baseline {states} · accepted {row['accepted_designs']}")
        for engine, check in row["reproduction"].items():
            for metric, miss in check["failed_metrics"].items():
                emit(f"{engine} {metric}: {miss['observed']} vs {miss['reference']} ± {miss['tolerance']}")
    elif kind == "diagnostic":
        state = "passed" if row["passed"] else "failed"
        emit(f"#{n} diagnostic {row['check']} {state} · restart {row['restart_baseline']}")
        for check in row.get("observations", []):
            if not check.get("passed", True):
                emit(f"Failed check: {check.get('field', row['check'])}")
    elif kind == "planner_rejection":
        emit(f"#{n} invalid planner reply on attempt {row['attempt']}: {row['cause']}")
    elif kind == "planner_error":
        emit(f"#{n} planner error in {row['agent']}: {row.get('cause', row['error_type'])}")
    elif kind == "http_response" and row["status"] >= 400:
        emit(f"#{n} HTTP {row['status']} for request #{row['request']}")
    elif kind == "http_error":
        emit(f"#{n} request #{row['request']} failed: {row['error'][:200]}")


def export(folder, replay):
    from pvagent.__main__ import manifest
    from pvagent.archive import archive
    from pvagent.physics import digest

    path = folder.with_name(folder.name + ".zip")
    receipt = folder / "notebook-archive.json"
    if path.exists() and receipt.is_file():
        recorded = json.loads(receipt.read_bytes())
        if (recorded["journal_head"] == replay["journal_head"] and recorded["verified"]
                and digest(path) == recorded["sha256"]):
            return path, recorded["sha256"]
        raise ValueError("Existing ZIP or receipt differs from the verified campaign. Preserve it separately.")
    report = archive(folder, path, manifest()["inputs"])
    if not report["verified"] or report["journal_head"] != replay["journal_head"]:
        raise ValueError("Archive audit did not match the replayed journal")
    staged = receipt.with_suffix(".tmp")
    staged.write_text(json.dumps(report, indent=2), encoding="utf-8")
    staged.replace(receipt)
    return path, report["sha256"]


def campaign(folder, emit):
    from filelock import FileLock
    from pvagent.__main__ import main, verify
    from pvagent.journal import Journal
    from pvagent.next_protocol import load_next_protocol
    from pvagent.physics import check_inputs
    from pvagent.studies import load_study

    check_inputs()
    previous = None
    if (folder / "journal.sqlite3").exists():
        journal = Journal(folder)
        with contextlib.closing(journal.db):
            journal.verify()
            has_study = (folder / "inputs/study.json").is_file()
            for n, _, kind, row, *_ in journal.events():
                if kind == "manifest" and "--study" in sys.argv and not has_study:
                    raise ValueError("This run is already locked to the bundled study")
                previous = row if kind == "run_status" else None
                if kind in {"tool_result", "critic", "diagnostic"}:
                    progress(emit, n, kind, row)
            if "--study" in sys.argv:
                sha = sys.argv[sys.argv.index("--study-sha256")+1]
                if has_study and load_study(journal)["study_sha256"] != sha:
                    raise ValueError("A different study was locked in this directory")
            if previous and previous["status"] == "REFERENCE_ONLY":
                raise ValueError("Choose a screening campaign directory")
            # A stop may occur after the terminal transaction but before the atomic rename.
            # Restore only a missing mirror. A changed one must still fail normal replay.
            if previous and not (folder / "result.json").exists():
                tmp = folder / "notebook-result.tmp"
                tmp.write_text(json.dumps(previous, indent=2), encoding="utf-8")
                tmp.replace(folder / "result.json")
    if not previous or previous["status"] == "BLOCKED":
        emit("Starting or resuming the four-role campaign")
        errors = io.StringIO()
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
                main(on_event=lambda *event: progress(emit, *event))
        except SystemExit as exc:
            raise ValueError(errors.getvalue().strip().splitlines()[-1]) from exc
    else:
        emit("Reusing the final journal without another simulation")
    os.environ.pop("LLM_API_KEY", None)
    emit("Replaying the journal and raw curves")
    with FileLock(str(folder / ".run.lock"), timeout=1):
        journal = Journal(folder)
        with contextlib.closing(journal.db):
            protocol = load_next_protocol(journal, load_study(journal))
            report = verify(journal, protocol)
            result = json.loads((folder / "result.json").read_bytes())
        emit(f"Status: {report['status']} · replay verified · journal {report['journal_head']}")
        emit(f"Evidence: {folder}")
        if report["status"] != "TARGET_MET":
            emit("Blocker: " + result["message"])
            return 2
        emit(f"Accepted designs: {report['accepted_designs']}. Building or checking the verified archive.")
        path, checksum = export(folder, report)
        emit(f"Verified ZIP: {path}")
        emit(f"SHA-256: {checksum}")
        return 0


def worker():
    sys.path.insert(0, str(ROOT))
    output = sys.stdout
    secret = ""

    def emit(message):
        if secret:
            message = message.replace(secret, "[redacted]")
        print(PREFIX + " ".join(message.splitlines()), file=output, flush=True)

    try:
        if sys.version_info[:2] != (3, 12):
            raise RuntimeError("Expected Python 3.12 in the isolated environment")
        os.environ.update(dict(zip(SETTINGS, json.loads(sys.stdin.readline()), strict=True)))
        secret = os.environ["LLM_API_KEY"]
        from filelock import FileLock
        folder = Path(sys.argv[3])
        folder.mkdir(parents=True, exist_ok=True)
        with FileLock(str(folder / ".notebook.lock"), timeout=1):
            return campaign(folder, emit)
    except Exception as exc:
        emit(f"Status: BLOCKED · {type(exc).__name__}: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(worker())

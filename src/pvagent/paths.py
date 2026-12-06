"""Locations of the repository root, bundled data and run outputs."""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR / "data"
PROMPT_DIR = PACKAGE_DIR / "agent" / "prompts"


def repo_root() -> Path:
    """Directory holding TARGET.lock.json (override with PVAGENT_ROOT)."""
    env = os.environ.get("PVAGENT_ROOT")
    if env:
        return Path(env).resolve()
    for start in (Path.cwd(), PACKAGE_DIR):
        for candidate in (start, *start.parents):
            if (candidate / "TARGET.lock.json").is_file():
                return candidate
    raise FileNotFoundError(
        "TARGET.lock.json not found; run from the repository or set PVAGENT_ROOT."
    )


def runs_dir() -> Path:
    path = Path(os.environ.get("PVAGENT_RUNS_DIR") or (repo_root() / "runs"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def cache_dir() -> Path:
    path = Path(os.environ.get("PVAGENT_CACHE_DIR") or (repo_root() / ".cache"))
    path.mkdir(parents=True, exist_ok=True)
    return path

"""Shared plumbing for tools: context, outcome type and a recording HTTP client."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from ..ledger import content_hash
from ..locks import Locks
from ..records import CrossValidationRecord, EvidenceRecord, SimulationRecord

USER_AGENT = "pvagent/0.1 (computational PV screening agent)"


class HttpError(RuntimeError):
    pass


class HttpClient:
    """GET/POST with retries and an on-disk record of every response.

    mode 'live'        - always ask the network, store the answer;
    mode 'cache_first' - reuse a stored answer when there is one;
    mode 'offline'     - stored answers only (fails on a miss).
    """

    def __init__(self, cache_dir: Path | None, mode: str | None = None, timeout: float = 30.0):
        self.cache_dir = cache_dir
        self.mode = mode or os.environ.get("PVAGENT_HTTP_MODE", "live")
        self.timeout = timeout
        if cache_dir:
            cache_dir.mkdir(parents=True, exist_ok=True)

    def _cache_path(self, key: str) -> Path | None:
        return self.cache_dir / f"{key}.json" if self.cache_dir else None

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        json_body: Any = None,
        headers: dict | None = None,
        retries: int = 2,
        backoff_s: float = 2.0,
    ) -> str:
        key = content_hash({"m": method, "u": url, "p": params, "b": json_body})
        path = self._cache_path(key)
        if self.mode in ("cache_first", "offline") and path and path.exists():
            return json.loads(path.read_text())["text"]
        if self.mode == "offline":
            raise HttpError(f"offline mode and no stored response for {url}")
        last = "no attempt made"
        for attempt in range(retries + 1):
            try:
                response = httpx.request(
                    method, url, params=params, json=json_body, timeout=self.timeout,
                    headers={"User-Agent": USER_AGENT, **(headers or {})}, follow_redirects=True,
                )
            except httpx.HTTPError as exc:
                last = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 200:
                    if path:
                        path.write_text(json.dumps({"url": url, "params": params, "text": response.text}))
                    return response.text
                last = f"HTTP {response.status_code}: {response.text[:160]}"
                if response.status_code not in (429, 500, 502, 503, 504):
                    break
            if attempt < retries:
                time.sleep(backoff_s * (attempt + 1))
        raise HttpError(last)

    def get_json(self, url: str, **kwargs) -> Any:
        return json.loads(self.request("GET", url, **kwargs))

    def post_json(self, url: str, body: Any, **kwargs) -> Any:
        return json.loads(self.request("POST", url, json_body=body, **kwargs))

    def get_text(self, url: str, **kwargs) -> str:
        return self.request("GET", url, **kwargs)


@dataclass
class Records:
    """Everything the tools have produced so far in this campaign."""

    evidence: list[EvidenceRecord] = field(default_factory=list)
    simulations: list[SimulationRecord] = field(default_factory=list)
    cross_validations: list[CrossValidationRecord] = field(default_factory=list)

    def evidence_by_id(self, evidence_id: str) -> EvidenceRecord | None:
        return next((e for e in self.evidence if e.evidence_id == evidence_id), None)

    def simulation_by_id(self, record_id: str) -> SimulationRecord | None:
        return next((s for s in self.simulations if s.record_id == record_id), None)


@dataclass
class ToolContext:
    locks: Locks
    records: Records
    run_dir: Path
    http: HttpClient
    gates_passed: set[str] = field(default_factory=set)
    allow_candidates_without_gates: bool = False

    def artifact_dir(self, name: str) -> Path:
        path = self.run_dir / name
        path.mkdir(parents=True, exist_ok=True)
        return path


class ToolOutcome(BaseModel):
    """What a tool hands back: a compact summary for the model and typed records for the benchmark."""

    tool: str
    ok: bool
    summary: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    evidence: EvidenceRecord | None = None
    simulation: SimulationRecord | None = None
    cross_validation: CrossValidationRecord | None = None
    halt: dict[str, Any] | None = None

    def for_model(self, max_chars: int = 6000) -> str:
        payload = {"ok": self.ok, **self.summary}
        if self.error:
            payload["error"] = self.error
        text = json.dumps(payload, ensure_ascii=False, default=str)
        return text if len(text) <= max_chars else text[: max_chars - 40] + ' ... "truncated": true}'

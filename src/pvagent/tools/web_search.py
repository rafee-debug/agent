"""General web search: the fallback when the literature and database tools come up empty.

Uses Tavily when TAVILY_API_KEY is set, otherwise the keyless `ddgs` meta-search
package, and Wikipedia's search API when neither returns anything relevant.
Web hits are the weakest evidence the agent can hold.
"""

from __future__ import annotations

import os
import re

from pydantic import BaseModel, Field

from ..records import EvidenceItem, EvidenceRecord
from .base import HttpError, ToolContext, ToolOutcome

DDGS_BACKENDS = ("duckduckgo", "google", "bing", "brave", "yahoo")


class WebSearchArgs(BaseModel):
    rationale: str = Field(description="One sentence: why the literature and database tools were not enough.")
    query: str
    max_results: int = Field(default=5, ge=1, le=8)


def _tavily(ctx: ToolContext, query: str, limit: int) -> list[EvidenceItem]:
    data = ctx.http.post_json(
        "https://api.tavily.com/search",
        {"api_key": os.environ["TAVILY_API_KEY"], "query": query, "max_results": limit},
    )
    return [
        EvidenceItem(source="tavily", title=r.get("title"), url=r.get("url"), data={"snippet": (r.get("content") or "")[:400]})
        for r in data.get("results") or []
    ]


def _relevant(query: str, title: str | None, body: str | None) -> bool:
    """Keyless backends sometimes answer with unrelated pages; keep hits that share words with the query."""
    words = {w for w in re.findall(r"[a-z0-9]{4,}", query.lower())}
    text = f"{title or ''} {body or ''}".lower()
    return sum(w in text for w in words) >= min(2, len(words))


def _ddgs(query: str, limit: int) -> tuple[list[EvidenceItem], str, dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError as exc:
        raise HttpError("the 'ddgs' package is not installed (pip install 'pvagent[web]')") from exc
    errors: dict[str, str] = {}
    for backend in DDGS_BACKENDS:
        try:
            hits = DDGS(timeout=15).text(query, max_results=limit, backend=backend)
        except Exception as exc:  # the package raises its own exception types per backend
            errors[backend] = str(exc)[:80]
            continue
        hits = [h for h in hits or [] if _relevant(query, h.get("title"), h.get("body"))]
        if hits:
            return [
                EvidenceItem(source=f"web:{backend}", title=h.get("title"), url=h.get("href"), data={"snippet": (h.get("body") or "")[:400]})
                for h in hits
            ], backend, errors
        errors.setdefault(backend, "only unrelated pages returned")
    raise HttpError("no web search backend returned relevant results: " + "; ".join(f"{k}: {v}" for k, v in errors.items()))


def _wikipedia(ctx: ToolContext, query: str, limit: int) -> list[EvidenceItem]:
    """Last resort when no general search backend answers: Wikipedia's public search API."""
    data = ctx.http.get_json(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json"},
    )
    items = []
    for hit in data.get("query", {}).get("search", []):
        snippet = re.sub(r"<[^>]+>", "", hit.get("snippet", ""))
        items.append(EvidenceItem(source="web:wikipedia", title=hit.get("title"),
                                  url="https://en.wikipedia.org/wiki/" + hit.get("title", "").replace(" ", "_"),
                                  data={"snippet": snippet[:400]}))
    return items


def web_search(args: WebSearchArgs, ctx: ToolContext, evidence_id: str) -> ToolOutcome:
    failed: dict[str, str] = {}
    items: list[EvidenceItem] = []
    used = None
    if os.environ.get("TAVILY_API_KEY"):
        try:
            items, used = _tavily(ctx, args.query, args.max_results), "tavily"
        except (HttpError, KeyError, ValueError) as exc:
            failed["tavily"] = str(exc)[:160]
    if used is None:
        try:
            items, used, backend_errors = _ddgs(args.query, args.max_results)
            failed.update(backend_errors)
        except HttpError as exc:
            failed["ddgs"] = str(exc)[:300]
    if used is None:
        try:
            items = _wikipedia(ctx, args.query, args.max_results)
            if items:
                used = "wikipedia"
            else:
                failed["wikipedia"] = "no results"
        except (HttpError, KeyError, ValueError) as exc:
            failed["wikipedia"] = str(exc)[:160]
    if used is None:
        return ToolOutcome(tool="web_search", ok=False, summary={"sources_failed": failed}, error="web search unavailable")
    record = EvidenceRecord(
        evidence_id=evidence_id, kind="web", query={"query": args.query},
        sources_ok=[used], sources_failed=failed, items=items,
    )
    return ToolOutcome(
        tool="web_search", ok=True, evidence=record,
        summary={
            "evidence_id": evidence_id,
            "backend": used,
            "results": [{"title": i.title, "url": i.url, "snippet": i.data.get("snippet")} for i in items],
            "note": "Unreviewed web pages. Do not take a number from here into a simulation without a primary source.",
        },
    )

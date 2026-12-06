"""Literature search: arXiv and Semantic Scholar, with OpenAlex as the keyless fallback.

Semantic Scholar's unauthenticated search pool is often rate limited (HTTP 429).
When that happens the tool says so and uses OpenAlex for journal coverage rather
than returning arXiv alone. Set S2_API_KEY for a dedicated Semantic Scholar quota.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Literal

from pydantic import BaseModel, Field

from ..records import EvidenceItem, EvidenceRecord
from .base import HttpClient, HttpError, ToolContext, ToolOutcome

ARXIV_URL = "https://export.arxiv.org/api/query"
S2_URL = "https://api.semanticscholar.org/graph/v1/paper"
OPENALEX_URL = "https://api.openalex.org/works"
CROSSREF_URL = "https://api.crossref.org/works"
ATOM = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_STOPWORDS = {"a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or", "the", "to", "with", "vs"}


class SearchLiteratureArgs(BaseModel):
    rationale: str = Field(description="One sentence: what you need to learn and why it matters for the next decision.")
    query: str = Field(description="Search terms, e.g. 'wide band gap perovskite open-circuit voltage loss tandem'.")
    doi: str | None = Field(default=None, description="Look up one paper by DOI instead of searching.")
    source: Literal["auto", "arxiv", "semantic_scholar", "openalex"] = Field(
        default="auto", description="'auto' queries arXiv and Semantic Scholar (OpenAlex if Semantic Scholar is unavailable)."
    )
    max_results: int = Field(default=5, ge=1, le=10)
    year_from: int | None = Field(default=None, description="Ignore papers published before this year.")


def normalise_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", doi.strip(), flags=re.I).lower()


def _clip(text: str | None, limit: int = 500) -> str | None:
    if not text:
        return None
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def search_arxiv(http: HttpClient, query: str, max_results: int, year_from: int | None) -> list[EvidenceItem]:
    words = [w for w in re.findall(r"[A-Za-z0-9\-/\.]+", query) if w.lower() not in _STOPWORDS][:10]
    if not words:
        return []
    text = http.get_text(
        ARXIV_URL,
        params={"search_query": " AND ".join(f"all:{w}" for w in words), "start": 0,
                "max_results": max_results * 2 if year_from else max_results, "sortBy": "relevance"},
    )
    items = []
    for entry in ET.fromstring(text).findall("a:entry", ATOM):
        year = int((entry.findtext("a:published", default="0000", namespaces=ATOM))[:4])
        if year_from and year < year_from:
            continue
        url = entry.findtext("a:id", default="", namespaces=ATOM)
        items.append(
            EvidenceItem(
                source="arxiv",
                item_id="arXiv:" + url.rsplit("/abs/", 1)[-1],
                title=_clip(entry.findtext("a:title", default="", namespaces=ATOM), 300),
                doi=normalise_doi(entry.findtext("arxiv:doi", default=None, namespaces=ATOM)),
                url=url,
                year=year,
                data={
                    "authors": [a.findtext("a:name", default="", namespaces=ATOM) for a in entry.findall("a:author", ATOM)][:5],
                    "abstract": _clip(entry.findtext("a:summary", default="", namespaces=ATOM)),
                },
            )
        )
    return items[:max_results]


def _s2_item(paper: dict) -> EvidenceItem:
    return EvidenceItem(
        source="semantic_scholar",
        item_id=paper.get("paperId"),
        title=_clip(paper.get("title"), 300),
        doi=normalise_doi((paper.get("externalIds") or {}).get("DOI")),
        url=paper.get("url"),
        year=paper.get("year"),
        data={
            "authors": [a.get("name") for a in (paper.get("authors") or [])][:5],
            "venue": paper.get("venue"),
            "citations": paper.get("citationCount"),
            "abstract": _clip(paper.get("abstract")),
        },
    )


_S2_FIELDS = "title,year,authors,venue,externalIds,abstract,citationCount,url"


def _s2_headers() -> dict:
    key = os.environ.get("S2_API_KEY")
    return {"x-api-key": key} if key else {}


def search_semantic_scholar(http: HttpClient, query: str, max_results: int, year_from: int | None) -> list[EvidenceItem]:
    params = {"query": query, "limit": max_results, "fields": _S2_FIELDS}
    if year_from:
        params["year"] = f"{year_from}-"
    data = http.get_json(f"{S2_URL}/search", params=params, headers=_s2_headers(), retries=1)
    return [_s2_item(p) for p in data.get("data") or []]


def _openalex_item(work: dict) -> EvidenceItem:
    inverted = work.get("abstract_inverted_index") or {}
    positions = sorted((pos, word) for word, places in inverted.items() for pos in places)
    venue = ((work.get("primary_location") or {}).get("source") or {}).get("display_name")
    return EvidenceItem(
        source="openalex",
        item_id=(work.get("id") or "").rsplit("/", 1)[-1] or None,
        title=_clip(work.get("title"), 300),
        doi=normalise_doi(work.get("doi")),
        url=work.get("doi") or work.get("id"),
        year=work.get("publication_year"),
        data={
            "authors": [a.get("author", {}).get("display_name") for a in (work.get("authorships") or [])][:5],
            "venue": venue,
            "citations": work.get("cited_by_count"),
            "abstract": _clip(" ".join(word for _, word in positions)),
        },
    )


_OPENALEX_SELECT = "id,doi,title,publication_year,cited_by_count,authorships,primary_location,abstract_inverted_index"


def _openalex_params(extra: dict) -> dict:
    params = {"select": _OPENALEX_SELECT, **extra}
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    return params


def search_openalex(http: HttpClient, query: str, max_results: int, year_from: int | None) -> list[EvidenceItem]:
    extra = {"search": query, "per-page": max_results}
    if year_from:
        extra["filter"] = f"from_publication_date:{year_from}-01-01"
    data = http.get_json(OPENALEX_URL, params=_openalex_params(extra))
    return [_openalex_item(w) for w in data.get("results") or []]


def lookup_doi(http: HttpClient, doi: str) -> tuple[list[EvidenceItem], dict[str, str]]:
    """One paper by DOI: Semantic Scholar, then OpenAlex, then Crossref."""
    failed: dict[str, str] = {}
    try:
        return [_s2_item(http.get_json(f"{S2_URL}/DOI:{doi}", params={"fields": _S2_FIELDS}, headers=_s2_headers(), retries=1))], failed
    except HttpError as exc:
        failed["semantic_scholar"] = str(exc)[:120]
    try:
        return [_openalex_item(http.get_json(f"{OPENALEX_URL}/doi:{doi}", params=_openalex_params({})))], failed
    except HttpError as exc:
        failed["openalex"] = str(exc)[:120]
    try:
        msg = http.get_json(f"{CROSSREF_URL}/{doi}")["message"]
        year = ((msg.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        return [
            EvidenceItem(
                source="crossref", item_id=msg.get("DOI"), title=_clip((msg.get("title") or [None])[0], 300),
                doi=normalise_doi(msg.get("DOI")), url=msg.get("URL"), year=year,
                data={"authors": [a.get("family") for a in (msg.get("author") or [])][:5],
                      "venue": (msg.get("container-title") or [None])[0], "citations": msg.get("is-referenced-by-count")},
            )
        ], failed
    except HttpError as exc:
        failed["crossref"] = str(exc)[:120]
    return [], failed


_BACKENDS = {"arxiv": search_arxiv, "semantic_scholar": search_semantic_scholar, "openalex": search_openalex}


def search_literature(args: SearchLiteratureArgs, ctx: ToolContext, evidence_id: str) -> ToolOutcome:
    items: list[EvidenceItem] = []
    ok: list[str] = []
    failed: dict[str, str] = {}
    doi = normalise_doi(args.doi)
    if doi:
        items, failed = lookup_doi(ctx.http, doi)
        ok = sorted({i.source for i in items})
    else:
        order = ["arxiv", "semantic_scholar"] if args.source == "auto" else [args.source]
        for name in order:
            try:
                items += _BACKENDS[name](ctx.http, args.query, args.max_results, args.year_from)
                ok.append(name)
            except (HttpError, ET.ParseError, ValueError, KeyError) as exc:
                failed[name] = str(exc)[:160]
        if args.source == "auto" and "semantic_scholar" in failed:
            try:
                items += search_openalex(ctx.http, args.query, args.max_results, args.year_from)
                ok.append("openalex")
            except (HttpError, ValueError, KeyError) as exc:
                failed["openalex"] = str(exc)[:160]
    seen: set[str] = set()
    unique = []
    for item in items:
        key = item.doi or (item.title or "").lower()
        if key and key not in seen:
            seen.add(key)
            unique.append(item)
    record = EvidenceRecord(
        evidence_id=evidence_id, kind="literature",
        query={"query": args.query, "doi": doi, "source": args.source, "year_from": args.year_from},
        sources_ok=ok, sources_failed=failed, items=unique,
    )
    summary = {
        "evidence_id": evidence_id,
        "sources_ok": ok,
        "sources_failed": failed,
        "n_results": len(unique),
        "results": [
            {"source": i.source, "id": i.item_id, "title": i.title, "year": i.year, "doi": i.doi,
             "venue": i.data.get("venue"), "citations": i.data.get("citations"), "abstract": _clip(i.data.get("abstract"), 320)}
            for i in unique
        ],
        "note": "Abstracts are not full texts: a number that is not in the abstract has not been verified.",
    }
    success = bool(ok)
    return ToolOutcome(
        tool="search_literature", ok=success, summary=summary,
        error=None if success else "no literature source could be reached: " + "; ".join(f"{k}: {v}" for k, v in failed.items()),
        evidence=record if success else None,
    )

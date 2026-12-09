"""Read-only scholarly and materials tools. Raw HTTP exchanges are archived by the caller."""
import json
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote

from bs4 import BeautifulSoup


def literature(http, provider, query):
    if provider == "semantic_scholar":
        fields = "title,authors,year,url,externalIds,abstract"
        headers = {"x-api-key": os.environ["S2_API_KEY"]} if os.getenv("S2_API_KEY") else {}
        base = "https://api.semanticscholar.org/graph/v1/paper/"
        if query.lower().startswith("doi:"):
            row = http("GET", base + query, params={"fields": fields}, headers=headers).json()
            return {"provider": provider, "query": query, "papers": [row]}
        row = http("GET", base + "search", params={"query": query, "limit": 4,
                   "fields": fields}, headers=headers).json()
        return {"provider": provider, "query": query, "papers": row["data"]}

    if provider != "arxiv":
        raise ValueError("Unknown literature provider")
    try:
        r = http("GET", "https://export.arxiv.org/api/query", params={
                 "search_query": "all:" + query, "max_results": 4}, timeout=12)
        root = ET.fromstring(r.content)
        atom = "{http://www.w3.org/2005/Atom}"
        if root.tag != atom + "feed":
            raise ValueError("Unexpected arXiv API response")
        papers = [{"title": " ".join(e.findtext(atom+"title").split()),
                   "url": e.findtext(atom+"id"), "abstract": e.findtext(atom+"summary")}
                  for e in root.findall(atom+"entry")]
        if any(p["title"] == "Error" for p in papers):
            raise ValueError("arXiv feed returned an error entry")
        return {"provider": "arXiv Atom API", "query": query, "papers": papers}
    except (OSError, ValueError, ET.ParseError) as exc:
        # The canonical arXiv search site is an independent route to the same archive.
        r = http("GET", "https://arxiv.org/search/", params={"query": query, "searchtype": "all"})
        soup = BeautifulSoup(r.content, "html.parser")
        papers = [{"title": " ".join(x.select_one(".title").stripped_strings),
                   "url": x.select_one(".list-title a")["href"]}
                  for x in soup.select(".arxiv-result")[:4]]
        if not papers and "no results" not in soup.get_text(" ", strip=True).lower():
            raise ValueError("arXiv fallback returned an unrecognized search page")
        return {"provider": "arXiv search", "primary_error": type(exc).__name__,
                "query": query, "papers": papers}


def _citation_graph(http, doi, relation, edge_key):
    if not isinstance(doi, str) or not re.fullmatch(r"10\.[0-9]{4,9}/\S+", doi):
        raise ValueError("Expected a DOI such as 10.3390/pr14091415")
    base = "https://api.semanticscholar.org/graph/v1/paper/"
    headers = {"x-api-key": os.environ["S2_API_KEY"]} if os.getenv("S2_API_KEY") else {}
    # Edge pages do not echo the source DOI. Verify the parent record before
    # interpreting any edges (including a successful empty page).
    parent_url = base + "DOI:" + quote(doi, safe="/")
    source = http("GET", parent_url, params={"fields": "externalIds,title"}, headers=headers).json()
    ids = source.get("externalIds") if isinstance(source, dict) else None
    if (not isinstance(ids, dict) or not isinstance(ids.get("DOI"), str)
            or ids["DOI"].casefold() != doi.casefold()
            or not isinstance(source.get("paperId"), str) or not source["paperId"]):
        raise ValueError("Semantic Scholar did not confirm the source DOI")
    url = parent_url + "/" + relation
    offset, papers = 0, []
    while True:
        page = http("GET", url, headers=headers, params={
            "offset": offset, "limit": 100, "fields": "title,year,authors,abstract,externalIds"}).json()
        if (not isinstance(page, dict) or type(page.get("offset")) is not int
                or page["offset"] != offset or not isinstance(page.get("data"), list)):
            raise ValueError(f"Unrecognized Semantic Scholar {relation} page")
        for edge in page["data"]:
            paper = edge.get(edge_key) if isinstance(edge, dict) else None
            if (not isinstance(paper, dict) or not isinstance(paper.get("title"), str)
                    or not paper["title"].strip()
                    or not isinstance(paper.get("authors"), list)
                    or not isinstance(paper.get("abstract"), (str, type(None)))
                    or not isinstance(paper.get("externalIds"), (dict, type(None)))
                    or not isinstance(paper.get("year"), (int, type(None)))):
                raise ValueError(f"Unrecognized Semantic Scholar {edge_key} record")
            papers.append(paper)
        next_offset = page.get("next")
        if next_offset is None:
            break
        if type(next_offset) is not int or next_offset != offset + len(page["data"]) or next_offset <= offset:
            raise ValueError("Unexpected Semantic Scholar pagination offset")
        offset = next_offset
    return {"provider": "semantic_scholar", "query": doi, "relation": relation,
            "source": source, "papers": papers}


def citations(http, doi):
    """Return papers citing the DOI. The caller's HTTP transport records each exchange."""
    return _citation_graph(http, doi, "citations", "citingPaper")


def references(http, doi):
    """Return papers cited by the DOI."""
    return _citation_graph(http, doi, "references", "citedPaper")


def materials(http, formula):
    keys = ["entry_id", "results.material.chemical_formula_hill",
            "results.properties.electronic.band_gap.value",
            "results.properties.optoelectronic.solar_cell.efficiency",
            "results.properties.optoelectronic.solar_cell.open_circuit_voltage"]
    base = "https://nomad-lab.eu/prod/v1/api/v1/entries"
    data = http("GET", base, params={"results.material.chemical_formula_hill": formula,
                "page_size": 100, "include": keys}).json()
    if data["query"].get("name") != keys[1] or formula not in data["query"]["value"]["any"]:
        raise ValueError("NOMAD did not confirm the exact formula query")
    rows = []
    for item in data["data"]:
        record = item["results"]
        if record["material"]["chemical_formula_hill"] != formula:
            raise ValueError("NOMAD returned a different formula")
        props = record.get("properties", {})
        gaps = props.get("electronic", {}).get("band_gap", [])
        rows.append({"entry_id": item["entry_id"],
                     "reported_band_gaps_eV": [g["value"]/1.602176634e-19 for g in gaps if "value" in g],
                     "reported_device": props.get("optoelectronic", {}).get("solar_cell", {})})
    return {"provider": "NOMAD", "formula": formula, "total": data["pagination"]["total"],
            "returned": len(rows), "entries": rows,
            "interpretation": "Composition-matched records. Their device stacks and conditions may differ."}


def web_search(http, query):
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "web_search_exa", "arguments": {"query": query, "numResults": 3}}}
    r = http("POST", "https://mcp.exa.ai/mcp", json=payload,
             headers={"Accept": "application/json, text/event-stream"})
    if "text/event-stream" in r.headers.get("Content-Type", ""):
        # SSE uses UTF-8 and CR/LF delimiters. Other Unicode line separators
        # can appear inside a JSON string in the search results.
        stream = r.content.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        data = None
        for event in stream.split("\n\n"):
            lines = [s[5:].removeprefix(" ") for s in event.split("\n") if s.startswith("data:")]
            if lines:
                message = json.loads("\n".join(lines))
                if isinstance(message, dict) and message.get("id") == payload["id"]:
                    data = message
                    break
        if data is None:
            raise ValueError("Exa returned no matching JSON-RPC response")
    else:
        data = r.json()
    if "error" in data or data["result"].get("isError"):
        raise ValueError("Exa returned a tool error; see archived response")
    body = "\n".join(x["text"] for x in data["result"]["content"] if x["type"] == "text")
    links = list(dict.fromkeys(re.findall(r"https?://[^\s)]+", body)))
    if not links:
        raise ValueError("Exa returned no source links")
    return {"provider": "Exa web search", "query": query, "urls": links[:5], "excerpt": body[:1600]}


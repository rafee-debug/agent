"""Research intake. Bounded source queries, evidence-linked proposals, no locks or planner."""
import hashlib
import json
from urllib.parse import quote

from . import agent
from .device_record import validate_record
from .next_protocol import METRICS
from .physics import LOCK, ROOT
from .references import consistent, formulas, papers, relevance, words


def crossref(http, query):
    data = http("GET", "https://api.crossref.org/works", params={
        "query.bibliographic": query, "rows": 8, "filter": "type:journal-article",
        "select": "DOI,title,published,abstract"}).json()
    return crossref_papers(data["message"]["items"])


def crossref_papers(items):
    found = []
    for item in items:
        if not item.get("title"):
            continue
        found.append({"title": item["title"][0], "externalIds": {"DOI": item["DOI"]},
                      "abstract": item.get("abstract"),
                      "year": item.get("published", {}).get("date-parts", [[None]])[0][0]})
    return {"provider": "crossref", "papers": found}


def datasets(http, query):
    """Query the public repository, then fetch only fixed-name, size-bounded JSON inputs."""
    base = "https://zenodo.org/api/records"
    hits = http("GET", base, params={"q": query, "size": 10, "type": "dataset"}).json()["hits"]["hits"]
    records = []
    for hit in hits:
        for file in hit.get("files", []):
            if file["key"] != "pv-device.json" or not 0 < file["size"] <= 2_000_000:
                continue
            url = f"{base}/{int(hit['id'])}/files/pv-device.json/content"
            raw = http("GET", url).content
            if len(raw) != file["size"] or file["checksum"] != "md5:" + hashlib.md5(raw, usedforsecurity=False).hexdigest():
                raise ValueError("Repository file checksum mismatch")
            record = json.loads(raw)
            validate_record(record)
            links = hit["metadata"].get("related_identifiers", [])
            if any(link["identifier"].casefold() == record["reference_doi"].casefold() for link in links):
                records.append({"source": url, "record": record})
    return {"provider": "zenodo", "devices": records}


def library(topic):
    """Local published inputs are searchable offline. Include the pinned J-V reference."""
    p = json.loads(LOCK.read_bytes())
    local = []
    for path in sorted((ROOT / "studies").glob("*/pv-device.json")):
        if not path.resolve().is_relative_to(ROOT / "studies") or path.stat().st_size > 2_000_000:
            continue
        data = json.loads(path.read_bytes())
        validate_record(data)
        if relevance(topic, data["title"] + " " + data["composition"] + " " + data["reference_doi"]):
            local.append({"source": path.relative_to(ROOT).as_posix(), "record": data})
    return {"provider": "local", "devices": local,
            "benchmark": {"doi": p["source_doi"], "title": "Saygili · " + p["purpose"],
                          "composition": p["composition"], "hill_formula": p["hill_formula"],
                          "published": p["published"], "reference_rs": p["reference_rs_ohm_cm2"]}}


def candidate_records(topic, observations):
    ranked = papers(topic, observations)
    indexed = {p["doi"].casefold(): p for p in ranked}
    for event, output in observations:
        benchmark = output.get("benchmark")
        if benchmark:
            doi = benchmark["doi"].casefold()
            text = " ".join(benchmark[k] for k in ("title", "doi", "composition", "hill_formula"))
            score = relevance(topic, text + " resistance contact loss perovskite single junction")
            specific = "saygili" in words(topic) or doi in topic.casefold() or (
                {"sn", "pb"} <= words(topic) and words(topic) & {"resistance", "contact"})
            if specific and score > 0:
                indexed[doi] = {**benchmark, "model": "bundled", "source_event": event, "provider": "local",
                                "score": max(score, indexed.get(doi, {}).get("score", 0)),
                                "source": "reference/Pb0.5Sn0.5I2.xlsx"}
        for i, device in enumerate(output.get("devices", [])):
            data = device["record"]
            doi = data["reference_doi"].casefold()
            prior = indexed.get(doi)
            # Downloaded data must be corroborated by a matching bibliographic record.
            if output["provider"] != "local" and not prior:
                continue
            if prior and prior.get("model") and output["provider"] != "reviewer":
                continue
            metrics = data.get("published", prior["published"] if prior else {})
            if not consistent(metrics):
                continue
            indexed[doi] = dict(doi=data["reference_doi"], title=data["title"], model="native",
                                source_event=event, record=i, source=device["source"],
                                designs=[{k: d[k] for k in ("composition", "hill_formula", "citation", "reference_doi")}
                                         for d in data.get("designs", [])],
                                published=metrics, provider=output["provider"], hill_formula=data["hill_formula"],
                                reference_rs=validate_record(data), variants=data["series_resistances_ohm_cm2"],
                                metrics_event=event if "published" in data else prior["source_event"],
                                excerpts={} if "published" in data else prior["excerpts"],
                                score=prior["score"] if prior else relevance(topic, data["title"]))
    for paper in indexed.values():
        paper["missing_metrics"] = sorted(set(METRICS) - set(paper["published"]))
        paper["runnable"] = bool(paper["model"] and consistent(paper["published"]))
    return sorted(indexed.values(), key=lambda p: (not p["runnable"], -p["score"], -len(p["published"]), p["doi"]))


def observations(journal):
    return [(n, row["output"]) for n, _, row in journal.records("discovery_result")]


def proposal(topic, results, *, mission=None):
    options = candidate_records(topic, results)
    p = json.loads(LOCK.read_bytes())
    target = p["target"]["value"]
    if options and options[0]["runnable"]:
        target = max(target, round(options[0]["published"]["pce_pct"] + 0.5, 2))
    if mission:
        status = "AGENT_EVALUATING"
    else:
        status = "AWAITING_REVIEW" if any(c["runnable"] for c in options) else "NEEDS_EVIDENCE"
    return {"status": status,
            "topic": topic, "candidates": options, "absolute_tolerances": p["absolute_tolerances"],
            "suggested_target_pct": target, "spectrum": p["spectrum"],
            "temperature_K": p["temperature_K"], "incident_W_m2": p["incident_W_m2"]}


def index_device(journal):
    from .review import supplemental_record
    n, _, supplied = journal.latest("source_supplied")
    record = supplemental_record(journal, supplied)
    call = journal.log("discovery_call", {"role": "literature", "tool": "index_device",
                                          "args": {"source_event": n}})
    output = {"provider": "reviewer", "devices": [{"record": record, "source": supplied["citation"]}]}
    journal.log("discovery_result", {"call": call, "output": output})
    topic = journal.latest("topic")[2]["question"]
    journal.log("protocol_proposal", proposal(topic, observations(journal)))


def discover(journal):
    request = journal.latest("topic")[2]
    topic = request["question"]
    goal = request.get("mission")
    query = topic[:500] if goal else topic

    calls = {i: r for i, _, r in journal.records("discovery_call")}
    done = [calls[r["call"]] for _, _, r in journal.records("discovery_result", "discovery_error")]
    def search(tool, function, **args):
        if any(row["tool"] == tool and row["args"] == args for row in done):
            return
        call = journal.log("discovery_call", {"role": "literature", "tool": tool, "args": args})
        try:
            output = function(**args)
            journal.log("discovery_result", {"call": call, "output": output})
        except Exception as exc:
            # An unavailable provider is distinct from a successful empty search.
            journal.log("discovery_error", {"call": call, "error_type": type(exc).__name__})

    search("library", library, topic=topic)
    search("literature", lambda **kw: agent.literature(journal.http, **kw),
           provider="semantic_scholar", query=query)
    search("crossref", lambda **kw: crossref(journal.http, **kw), query=query)
    search("web", lambda **kw: agent.web_search(journal.http, **kw), query=query)
    search("datasets", lambda **kw: datasets(journal.http, **kw), query=query)
    if goal and goal["reference_doi"]:
        def exact(doi):
            url = "https://api.crossref.org/works/" + quote(doi, safe="")
            return crossref_papers([journal.http("GET", url).json()["message"]])

        search("crossref_doi", exact, doi=goal["reference_doi"])
        search("datasets", lambda **kw: datasets(journal.http, **kw), query=goal["reference_doi"])
    seeds = candidate_records(topic, observations(journal))
    for paper in seeds[:2]:
        search("literature", lambda **kw: agent.literature(journal.http, **kw),
               provider="semantic_scholar", query="DOI:" + paper["doi"])
        search("citations", lambda **kw: agent.citations(journal.http, **kw), doi=paper["doi"])
        search("references", lambda **kw: agent.references(journal.http, **kw), doi=paper["doi"])
    if goal:
        from .mission import choose
        current = observations(journal)
        if choose(proposal(topic, current, mission=goal), goal, current) is None:
            focus = [item for item in seeds
                     if not goal["reference_doi"] or item["doi"].casefold() == goal["reference_doi"]]
            for item in focus[:2]:
                search("datasets", lambda **kw: datasets(journal.http, **kw), query=item["doi"])
                search("web", lambda **kw: agent.web_search(journal.http, **kw),
                       query=item["title"][:180] + " photovoltaic J-V curve supplementary data")
            if not focus and not goal["reference_doi"]:
                search("datasets", lambda **kw: datasets(journal.http, **kw),
                       query=topic[:200] + " current voltage photovoltaic device")
    candidates = candidate_records(topic, observations(journal))
    known = [p["hill_formula"] for p in candidates if p.get("hill_formula")]
    known += list(formulas(topic + " " + " ".join(p["title"] for p in candidates)))
    if not known:
        # Search the materials index without treating a guess as a composition match.
        search("materials_index", lambda **kw: agent.web_search(journal.http, **kw),
               query="site:nomad-lab.eu " + query)
    for formula in list(dict.fromkeys(known))[:4]:
        search("materials", lambda **kw: agent.materials(journal.http, **kw), formula=formula)
    journal.log("protocol_proposal", proposal(topic, observations(journal), mission=goal))

"""A short, reproducible finding tied to the critic, source coverage and journal."""
import json
from .references import extract


def search_result(journal, protocol, report):
    """Search for the actual calculated result, with provenance separate from the verdict."""
    from .discovery import crossref
    from .retrieval import literature
    design = report["accepted_designs"][0]
    pair = measurements(report, design)
    formula = protocol.get("catalog", {}).get(design, protocol)["hill_formula"]
    query = (f"{protocol['reviewed_topic'][:160]} {formula} perovskite solar cell series resistance {pair[0]['rs']} ohm cm2 "
             f"efficiency {pair[0]['pce_pct']:.2f}%")
    for provider in ("crossref", "semantic_scholar"):
        call = journal.log("comparison_request", dict(provider=provider, query=query, design=design))
        try:
            data = (crossref(journal.http, query) if provider == "crossref"
                    else literature(journal.http, provider, query))
        except Exception as exc:
            journal.log("comparison_error", dict(call=call, error_type=type(exc).__name__))
        else:
            journal.log("comparison_result", dict(call=call, output=data))


def measurements(report, design):
    return [r for r in report["measurements"] if r.get("case", r["rs"]) == design]


def finding(events, protocol):
    """Generate only from a verified terminal journal. Never quote model prose."""
    n, _, kind, result, _, head = events[-1]
    if kind != "run_status":
        raise ValueError("No final verdict")
    approval = next(i for i, _, k, *_ in events if k in {"human_confirmation", "agent_review"})
    review_type = "automatic review" if protocol.get("mission") else "approval"
    lines = ["# HelioLoop", "", "Submitted question — " + protocol["reviewed_topic"], "",
             f"Reviewed reference {protocol['source_doi']} ({review_type} #{approval}).",
             f"Locked target {protocol['target']['value']}% PCE at 300 K, one sun AM1.5G.",
             f"Absolute tolerances {json.dumps(protocol['absolute_tolerances'], sort_keys=True)}.",
             f"Campaign status {result['status']} (event #{n})."]
    if result["status"] == "TARGET_MET":
        design = result["accepted_designs"][0]
        pair = measurements(result, design)
        if len(pair) != 2 or {r["engine"] for r in pair} != {"solcore", "helioloop_device"}:
            raise ValueError("Missing paired measurements")
        case = protocol.get("catalog", {}).get(design, protocol)
        lines.append(f"Critic-accepted simulation for {design} ({case['hill_formula']}) at {pair[0]['rs']} Ω·cm².")
        lines.extend(f"- {r['engine']} predicted {r['pce_pct']:.5f}% PCE ({r['curve']})." for r in pair)
        lines.append("This result applies only to the reviewed model and conditions. Experimental performance is unverified.")
        # Successful HTTP responses must actually fall inside the cited tool transaction.
        sources, compared, possible, failed = [], 0, [], []
        matched_reference = materials = False
        for i, utc, k, row, *_ in events:
            if k in {"comparison_error", "discovery_error"}:
                failed.append(str(i))
            if k not in {"comparison_result", "discovery_result", "tool_result"}:
                continue
            out = row["output"]
            provider = out.get("provider")
            if not provider or not any(t == "http_response" and 200 <= h["status"] < 300
                                       and row["call"] < h["request"] < i
                                       for _, _, t, h, *_ in events[row["call"]:i-1]):
                continue
            sources.append(f"{provider} #{i} at {utc}")
            if k == "tool_result" and row["tool"] == "materials" and provider == "NOMAD":
                materials |= out.get("formula") == protocol.get("catalog", {}).get(design, protocol)["hill_formula"]
            for paper in out.get("papers", []):
                if not isinstance(paper, dict):
                    continue
                doi = (paper.get("externalIds") or {}).get("DOI") if isinstance(paper.get("externalIds"), dict) else None
                if k != "comparison_result" and doi and str(doi).casefold() == protocol["source_doi"].casefold():
                    matched_reference = True
                if k != "comparison_result":
                    continue
                values, _, ambiguous = extract(str(paper.get("title") or "") + " " + str(paper.get("abstract") or ""))
                if "pce_pct" in ambiguous or "pce_pct" not in values:
                    continue
                compared += 1
                if any(abs(values["pce_pct"]-r["pce_pct"]) <= protocol["absolute_tolerances"]["pce_pct"] for r in pair):
                    possible.append(f"{doi or 'unidentified paper'} (#{i})")
        lines.append("Search evidence — " + (", ".join(sources) or "none verified") + ".")
        if failed:
            lines.append("Failed search events — " + ", ".join("#"+i for i in failed) + ".")
        if not (matched_reference and materials and compared):
            lines.append("NOT YET — insufficient verified reference, materials or comparable literature coverage.")
        elif possible:
            label = "Possible prior PCE matches" if protocol.get("mission") else "Possible PCE matches require review"
            lines.append(label + " — " + ", ".join(possible) + ".")
        else:
            lines.append(f"No PCE within the locked tolerance was found among {compared} unambiguous labelled "
                         "PCE observations in the dated comparison searches above.")
        lines.append("This search cannot establish priority or novelty.")
    else:
        lines.append("NOT YET — " + result["message"])
    lines.extend(["", f"Journal SHA-256 {head}", ""])
    return "\n".join(lines)


def write_finding(journal, protocol):
    from .__main__ import verify
    verify(journal, protocol)
    path = journal.root / "finding.md"
    staged = path.with_suffix(".tmp")
    staged.write_text(finding(list(journal.events()), protocol), encoding="utf-8")
    staged.replace(path)

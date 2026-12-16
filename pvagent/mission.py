"""Unattended, evidence-gated single-junction efficiency missions."""

import json
import math
import re

from .next_protocol import load_next_protocol
from .physics import LOCK
from .references import DOI


POLICY = "helioloop-evidence-v1"
ENDPOINT = "local:evidence-policy"
TARGET = re.compile(
    r"(?:\b(?:target(?:[\s_]+(?:pce|efficiency|metric))?|reach|achieve|exceed|to)\b\s*(?:[=:≥]|\b(?:of|is|to)\b)?\s*"
    r"(\d+(?:\.\d+)?)\s*%|\b(\d+(?:\.\d+)?)\s*%\s+(?:PCE\s+)?target\b)",
    re.IGNORECASE,
)


def parse_target(question, supplied=""):
    if supplied:
        target = float(supplied)
    else:
        values = {float(match[1] or match[2]) for match in TARGET.finditer(question)}
        if not values:
            return None
        if len(values) != 1:
            raise ValueError("Enter one absolute PCE target in the Target PCE field.")
        target, = values
    if not math.isfinite(target) or not 0 < target < 100:
        raise ValueError("Target PCE must be greater than 0% and below 100%.")
    return target


def request(question, target):
    doi = list(dict.fromkeys(match[0].rstrip(".,);]").casefold() for match in DOI.finditer(question)))
    if len(doi) > 1:
        raise ValueError("One reference DOI can be pinned per autonomous mission.")
    return {"policy": POLICY, "target_pct": parse_target(question, str(target)),
            "reference_doi": doi[0] if doi else None}


class EvidencePlanner:
    """Follow the first action in the existing evidence-ranked admissible menu."""

    endpoint = ENDPOINT
    model = POLICY

    @staticmethod
    def check_endpoint(journal):
        return None

    @staticmethod
    def pick(journal, choices, messages):
        return next(iter(choices))


def choose(review, goal, observations):
    dois = set()
    for _, evidence in observations:
        for paper in evidence.get("papers", []):
            ids = paper.get("externalIds") if isinstance(paper, dict) else None
            if isinstance(ids, dict) and isinstance(ids.get("DOI"), str):
                dois.add(ids["DOI"].casefold())
    for index, candidate in enumerate(review["candidates"]):
        doi = candidate["doi"].casefold()
        if (candidate["runnable"] and doi in dois
                and (goal["reference_doi"] is None or doi == goal["reference_doi"])
                and goal["target_pct"] > candidate["published"]["pce_pct"]):
            return index
    return None


def prepare(journal, question, target, inputs):
    """Resume evidence acquisition or reconstruct the approved lock after an interruption."""
    from .review import lock_review, observations, review_automatically, submit

    question = " ".join(question.split())
    goal = request(question, target)
    topic = journal.latest("topic")[2]
    if topic and topic != {"question": question, "inputs": inputs, "mission": goal}:
        raise ValueError("Mission question, target or implementation has changed.")
    if journal.latest("mission_status")[0]:
        journal.verify()
        return None
    if journal.latest("agent_review")[0]:
        journal.verify()
        if not journal.latest("next_protocol_lock")[0]:
            lock_review(journal, journal.latest("agent_review")[2]["draft"])
        return load_next_protocol(journal, json.loads(LOCK.read_bytes()))

    if not topic and re.search(r"\btandem\b|\bmulti[- ]?junction\b", question, re.I):
        journal.log("topic", {"question": question, "inputs": inputs, "mission": goal})
        journal.log("mission_status", {
            "status": "OUTSIDE_MODEL_SCOPE",
            "message": "The available automatic solver campaign covers single-junction devices. This question needs a tandem model.",
        })
        return None
    if not journal.latest("protocol_proposal")[0]:
        submit(journal, question, inputs, mission=goal)
    review = journal.latest("protocol_proposal")[2]
    choice = choose(review, goal, observations(journal))
    if choice is None:
        journal.log("mission_status", {
            "status": "EVIDENCE_GAP",
            "message": "The source and dataset searches did not establish an eligible, calibrated device below the requested PCE target. The target remains unverified.",
            "reference_doi": goal["reference_doi"],
            "candidates": len(review["candidates"]),
            "runnable": sum(bool(row["runnable"]) for row in review["candidates"]),
        })
        return None
    review_automatically(journal, choice=choice, target=target, inputs=inputs)
    return load_next_protocol(journal, json.loads(LOCK.read_bytes()))

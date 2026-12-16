"""Validate and archive next-run settings for the bundled single-junction device."""
import hashlib
import json
import math
from pathlib import Path
import re

ACTIVE = Path(__file__).resolve().parents[1] / "protocol" / "benchmark-device-v1.json"
METRICS = ("voc_V", "jsc_mA_cm2", "ff_pct", "pce_pct")


def read_draft(data):
    if not isinstance(data, dict) or set(data) != {"source_doi", "absolute_tolerances", "target_pct"}:
        raise ValueError("Supply the reference DOI, four tolerances, and efficiency target.")
    doi = data["source_doi"]
    if not isinstance(doi, str) or not re.fullmatch(r"10\.\d{4,9}/[^\s<>]+", doi) or len(doi) > 256:
        raise ValueError("Enter a DOI in the form 10.xxxx/suffix.")
    values = data["absolute_tolerances"]
    if not isinstance(values, dict) or set(values) != set(METRICS):
        raise ValueError("Supply Voc, Jsc, fill factor and PCE tolerances.")
    for value in values.values():
        if type(value) not in (int, float) or not 0 <= value < math.inf:
            raise ValueError("Tolerances must be finite and nonnegative.")
    target = data["target_pct"]
    if type(target) not in (int, float) or not 0 < target < 100:
        raise ValueError("Efficiency target must lie between 0 and 100 percent.")
    return data


def load_next_protocol(journal, protocol, path=None):
    archive = journal.root / "inputs" / "next-protocol.json"
    events = list(journal.events())
    locks = [row for _, _, kind, row, *_ in events if kind == "next_protocol_lock"]
    topic = journal.latest("topic")[2]
    if topic and not (journal.latest("human_confirmation")[0] or journal.latest("agent_review")[0]):
        if topic.get("mission"):
            raise ValueError("The mission must pass automatic review before its protocol can be locked")
        raise ValueError("A topic must be human-confirmed before a protocol can be locked")
    if not path and not locks:
        if archive.exists():
            raise ValueError("Missing next-run protocol lock.")
        return protocol
    if "catalog" in protocol:
        raise ValueError("Next-run settings apply to the bundled device. Use the study catalog for another device.")
    if not locks and any(kind == "manifest" for _, _, kind, *_ in events):
        raise ValueError("Use a fresh directory for edited protocol settings.")
    raw = (path if path else archive).read_bytes()
    draft = read_draft(json.loads(raw))
    digest = hashlib.sha256(raw).hexdigest()
    if locks:
        if len(locks) != 1 or locks[0]["sha256"] != digest or archive.read_bytes() != raw:
            raise ValueError("Next-run protocol differs from the archived lock.")
    else:
        archive.parent.mkdir(exist_ok=True)
        archive.write_bytes(raw)
        journal.log("next_protocol_lock", {"sha256": digest, "files": journal.hashes([archive])})
    locked = {**protocol, "baseline_source_doi": protocol["source_doi"],
              "source_doi": draft["source_doi"], "absolute_tolerances": draft["absolute_tolerances"],
              "target": {**protocol["target"], "value": draft["target_pct"]},
              "next_protocol_sha256": digest}
    if any(k == "topic" for _, _, k, *_ in events):
        from .review import reviewed_protocol
        return reviewed_protocol(journal, locked)
    return locked

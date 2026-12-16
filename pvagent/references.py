"""Deterministic reference extraction. Never combine numbers from separate records."""
import math
import re
from collections import Counter
from decimal import Decimal
from html import unescape

from .next_protocol import METRICS

DOI = re.compile(r"10\.\d{4,9}/[^\s<>\"?#]+", re.I)
LABELS = {
    "voc_V": (r"v\s*oc|open[- ]circuit voltage", r"mV|V"),
    "jsc_mA_cm2": (r"j\s*sc|short[- ]circuit current density", r"mA\s*/?\s*cm-?2|A\s*/?\s*m-?2"),
    "ff_pct": (r"ff|fill factor", r"%"),
    "pce_pct": (r"pce|power conversion efficiency|efficiency", r"%"),
}
SKIP = set("what which how where when will would should could does can did the and of with from "
           "find increase improve change cell cells solar photovoltaic photovoltaics for a an in on "
           "at is that to by its do their into this using efficiency performance pce device devices".split())


def words(text):
    text = re.sub(r"\b(tin|lead)\b", lambda m: {"tin": "sn", "lead": "pb"}[m[0]], text.casefold())
    return {w for w in re.findall(r"[a-z0-9]+", text) if w not in SKIP and len(w) >= 2}


def relevance(topic, text):
    wanted = words(topic)
    if not wanted and re.search(r"\b(solar|photovoltaics?)\b", topic, re.I):
        return float(bool(re.search(r"\b(solar|photovoltaics?|perovskite)\b", text, re.I)))
    return len(wanted & words(text)) / max(1, len(wanted))


def extract(text):
    """Read explicitly labelled values and units, rejecting ambiguous repeated metrics."""
    text = re.sub("<[^>]+>", "", unescape(text)).translate(str.maketrans("−⁻²₀₁₂₃₄₅₆₇₈₉", "--20123456789"))
    text = " ".join(text.replace("^", "").replace("_", "").split())
    values, evidence, ambiguous = {}, {}, []
    for key, (label, unit) in LABELS.items():
        pattern = (rf"\b(?:{label})\b(?:\s*\([^)]{{1,16}}\))?\s*"
                   rf"(?:(?:of|was|is|=|:|reached|up to)\s*)?(\d+(?:\.\d+)?)\s*({unit})(?!\w)")
        found = {}
        for match in re.finditer(pattern, text, re.I):
            # Convert the reported decimal before rounding once to binary floating point.
            scale = -3 if match[2].lower() == "mv" else 0
            if key == "jsc_mA_cm2" and match[2].lower().startswith("a"):
                scale = -1
            value = float(Decimal(match[1]).scaleb(scale))
            if math.isfinite(value) and value > 0:
                found[value] = match[0]
        if len(found) == 1:
            values[key], evidence[key] = next(iter(found.items()))
        elif len(found) > 1:
            ambiguous.append(key)
    return values, evidence, ambiguous


def consistent(values):
    if set(values) != set(METRICS) or not all(type(v) in (int, float) and math.isfinite(v) and v > 0
                                              for v in values.values()):
        return False
    expected = values["voc_V"] * values["jsc_mA_cm2"] * values["ff_pct"] / 100
    return (values["ff_pct"] < 100 and values["pce_pct"] < 100
            and abs(expected - values["pce_pct"]) <= min(0.25, 0.02 * values["pce_pct"]))


def formulas(text):
    """Exact integer chemical formulae only. NOMAD expects Hill ordering."""
    aliases = {"MAPbI3": "CH6I3NPb", "FAPbI3": "CH5I3N2Pb", "FASnI3": "CH5I3N2Sn"}
    elements = set(("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
                    "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce "
                    "Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn "
                    "Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl "
                    "Mc Lv Ts Og").split())
    if re.search(r"\bsilicon\b", text, re.I):
        yield "Si"
    for token in re.findall(r"\b(?:[A-Z][a-z]?\d{0,3}){2,}\b", text):
        if token in aliases:
            yield aliases[token]
        elif any(c.isdigit() or c.islower() for c in token):
            counts = Counter()
            for element, amount in re.findall(r"([A-Z][a-z]?)(\d*)", token):
                counts[element] += int(amount or 1)
            if not set(counts) <= elements or min(counts.values()) < 1:
                continue
            order = sorted(counts, key=lambda x: (0 if x == "C" else 1 if x == "H" and "C" in counts else 2, x))
            yield "".join(x + (str(counts[x]) if counts[x] > 1 else "") for x in order)


def papers(topic, observations):
    """Rank DOI-bearing primary records. Web links alone never establish a reference."""
    by_doi = {}
    for event, item in observations:
        for index, paper in enumerate(item.get("papers", [])):
            if not isinstance(paper, dict) or not isinstance(paper.get("externalIds"), dict):
                continue
            title = paper.get("title") or ""
            doi = paper["externalIds"].get("DOI") or ""
            abstract = paper.get("abstract") or ""
            if (not isinstance(doi, str) or not DOI.fullmatch(doi) or len(doi) > 256
                    or not isinstance(title, str) or not title or not isinstance(abstract, str)):
                continue
            score = relevance(topic, f"{title} {abstract} {doi}")
            if score < 0.2 and doi.casefold() not in topic.casefold():
                continue
            metrics, spans, ambiguous = extract(abstract)
            entry = dict(doi=doi, title=title, year=paper.get("year"), provider=item["provider"],
                         source_event=event, record=index, published=metrics, excerpts=spans,
                         ambiguous=ambiguous, score=score, model=None)
            prior = by_doi.get(doi.casefold())
            if prior is None or (len(metrics), score) > (len(prior["published"]), prior["score"]):
                by_doi[doi.casefold()] = entry
    return sorted(by_doi.values(), key=lambda p: (-p["score"], -len(p["published"]), p["doi"]))

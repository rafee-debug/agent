"""Physics literacy the tools need: reading compositions and sanity-checking gaps.

Only relations whose published form was read during the build are encoded.
Everything else must come from the literature and database tools at run time.
"""

from __future__ import annotations

import re
from math import gcd

# Organic A-site cations written as pseudo-elements in perovskite shorthand.
PSEUDO_ELEMENTS = {
    "MA": {"C": 1, "H": 6, "N": 1},  # CH3NH3
    "FA": {"C": 1, "H": 5, "N": 2},  # CH(NH2)2
}
A_SITE = {"MA", "FA", "Cs", "Rb", "K"}
B_SITE = {"Pb", "Sn", "Ge", "Bi", "Ag", "Sb", "Ti", "In"}
X_SITE = {"I", "Br", "Cl"}

_TOKEN = re.compile(r"\s*(MA|FA|[A-Z][a-z]?|\(|\)|\d+\.?\d*|\.\d+)")


class CompositionError(ValueError):
    pass


def parse_composition(formula: str) -> dict[str, float]:
    """Species amounts from e.g. 'Cs0.05(FA0.77MA0.23)0.95Pb(I0.77Br0.23)3'."""
    tokens, pos = [], 0
    text = formula.replace("[", "(").replace("]", ")")
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match:
            raise CompositionError(f"cannot read composition at: {text[pos:]!r}")
        tokens.append(match.group(1))
        pos = match.end()
    if not tokens:
        raise CompositionError("empty composition")

    def is_number(tok: str) -> bool:
        return tok[0].isdigit() or tok[0] == "."

    def group(index: int) -> tuple[dict[str, float], int]:
        amounts: dict[str, float] = {}
        while index < len(tokens) and tokens[index] != ")":
            tok = tokens[index]
            if tok == "(":
                inner, index = group(index + 1)
                if index >= len(tokens) or tokens[index] != ")":
                    raise CompositionError("unbalanced parentheses")
                index += 1
            elif is_number(tok):
                raise CompositionError(f"unexpected number {tok!r}")
            else:
                inner, index = {tok: 1.0}, index + 1
            factor = 1.0
            if index < len(tokens) and is_number(tokens[index]):
                factor, index = float(tokens[index]), index + 1
            for species, amount in inner.items():
                amounts[species] = amounts.get(species, 0.0) + amount * factor
        return amounts, index

    amounts, end = group(0)
    if end != len(tokens):
        raise CompositionError("unbalanced parentheses")
    return amounts


def elements_of(formula: str) -> set[str]:
    """Chemical elements in a composition, expanding MA and FA."""
    out: set[str] = set()
    for species in parse_composition(formula):
        out |= set(PSEUDO_ELEMENTS.get(species, {species: 1}))
    return out


def element_amounts(formula: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for species, amount in parse_composition(formula).items():
        for element, count in PSEUDO_ELEMENTS.get(species, {species: 1}).items():
            out[element] = out.get(element, 0.0) + amount * count
    return out


def reduced_integer_formula(formula: str) -> dict[str, int] | None:
    """Smallest integer element counts, or None for a non-stoichiometric alloy."""
    amounts = element_amounts(formula)
    for scale in range(1, 13):
        scaled = {el: amt * scale for el, amt in amounts.items()}
        if all(abs(v - round(v)) < 1e-6 for v in scaled.values()):
            counts = {el: int(round(v)) for el, v in scaled.items()}
            divisor = 0
            for value in counts.values():
                divisor = gcd(divisor, value)
            return {el: v // divisor for el, v in counts.items()}
    return None


def hill_formula(counts: dict[str, int]) -> str:
    """Hill order (C, H, then alphabetical), as NOMAD stores reduced formulas."""
    if "C" in counts:
        order = ["C"] + (["H"] if "H" in counts else []) + sorted(e for e in counts if e not in ("C", "H"))
    else:
        order = sorted(counts)
    return "".join(f"{el}{counts[el] if counts[el] != 1 else ''}" for el in order)


def same_compound(a: dict[str, int], b: dict[str, int]) -> bool:
    return a == b


def site_fractions(formula: str) -> dict[str, dict[str, float]]:
    """Normalised A-, B- and X-site occupations of an ABX3 composition."""
    amounts = parse_composition(formula)
    sites: dict[str, dict[str, float]] = {"A": {}, "B": {}, "X": {}}
    for species, amount in amounts.items():
        if species in A_SITE:
            sites["A"][species] = amount
        elif species in B_SITE:
            sites["B"][species] = amount
        elif species in X_SITE:
            sites["X"][species] = amount
        else:
            raise CompositionError(f"{species} is not a recognised perovskite site species")
    for occupants in sites.values():
        total = sum(occupants.values())
        if total > 0:
            for species in occupants:
                occupants[species] /= total
    return sites


def empirical_bandgap(formula: str) -> dict | None:
    """Published composition-to-gap relation, if one covers this composition.

    Returns {'bandgap_eV', 'relation', 'in_validity_range'} or None. Used only
    to warn when a gap supplied for a candidate disagrees with the relation.
    """
    try:
        sites = site_fractions(formula)
    except CompositionError:
        return None
    a_site, b_site, x_site = sites["A"], sites["B"], sites["X"]
    if set(b_site) != {"Pb"} or not x_site or not set(x_site) <= {"I", "Br"}:
        return None
    bromide = x_site.get("Br", 0.0)
    if set(a_site) == {"MA"}:
        return {
            "bandgap_eV": 1.57 + 0.39 * bromide + 0.33 * bromide**2,
            "relation": "Noh et al., Nano Lett. 13, 1764 (2013): Eg = 1.57 + 0.39x + 0.33x^2 for MAPb(I1-xBrx)3",
            "in_validity_range": True,
        }
    if set(a_site) == {"Cs"}:
        iodide = x_site.get("I", 0.0)
        return {
            "bandgap_eV": 2.21 - 0.45 * iodide,
            "relation": "Sutton et al., Adv. Energy Mater. 6, 1502458 (2016): linear fit to CsPb(IxBr1-x)3 onsets, x = 0.67-1",
            "in_validity_range": 0.67 - 1e-9 <= iodide <= 1.0,
        }
    if set(a_site) <= {"FA", "Cs"} and "FA" in a_site:
        cs_pct, br_pct = 100.0 * a_site.get("Cs", 0.0), 100.0 * bromide
        return {
            "bandgap_eV": 1.68 + 0.0023 * (cs_pct - 17.0) + 0.0057 * (br_pct - 25.0),
            "relation": (
                "slopes of Bush et al., ACS Energy Lett. 3, 428 (2018) (2.3 meV per % Cs, 5.7 meV per % Br), "
                "anchored at 1.68 eV for Cs17/Br25; a derived form, not an equation printed in the paper"
            ),
            "in_validity_range": 15.0 <= cs_pct <= 40.0 and 5.0 <= br_pct <= 30.0,
        }
    return None

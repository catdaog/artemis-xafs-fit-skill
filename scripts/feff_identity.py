"""Verify absorber and core hole using the actual FEFF input cards."""

from pathlib import Path
import re


EDGE_CODES = {"K": 1, "L1": 2, "L2": 3, "L3": 4}


def edge_name(value):
    token = (
        str(value)
        .strip()
        .upper()
        .translate(str.maketrans("₁₂₃", "123"))
        .replace("-", "")
    )
    token = {"LI": "L1", "LII": "L2", "LIII": "L3"}.get(token, token)
    if token not in EDGE_CODES:
        raise ValueError(
            f"Unsupported absorption edge {value!r}; expected K, L1, L2 or L3"
        )
    return token


def read_identity(path):
    from cif_tools import gemmi_module

    holes, absorbers = set(), set()
    potentials = False
    for line in (
        Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    ):
        fields = re.split(r"[\s,]+", re.split(r"[*!#]", line, maxsplit=1)[0].strip())
        card = fields[0].upper()
        if not card:
            continue
        if card in ("HOLE", "EDGE"):
            if len(fields) < 2:
                raise ValueError(f"{path}: missing value on {card} card")
            code = fields[1]
            if card == "HOLE" and code.isdigit():
                code = next((e for e, n in EDGE_CODES.items() if n == int(code)), code)
            holes.add(edge_name(code))
        if card.startswith("POTENT"):
            potentials = True
        elif card[0].isalpha():
            potentials = False
        elif potentials and card == "0" and len(fields) >= 2:
            z = int(fields[1])
            if not 1 <= z <= 118:
                raise ValueError(f"{path}: invalid atomic number at potential 0")
            absorbers.add(gemmi_module().Element(z).name)
    if len(absorbers) != 1 or len(holes) > 1:
        raise ValueError(
            f"{path}: ambiguous absorbing potential or conflicting edge cards"
        )
    return {
        "absorber": absorbers.pop(),
        "edge": next(iter(holes), "K"),
        "edge_basis": "input card" if holes else "FEFF6 default when HOLE is absent",
    }


def acquisition_identity(path):
    """Only use explicit absorber/edge metadata in a spectrum header."""
    values = {}
    keys = {
        "element.symbol": "absorber",
        "absorber": "absorber",
        "element.edge": "edge",
        "absorption edge": "edge",
        "edge": "edge",
    }
    with Path(path).open(encoding="utf-8-sig", errors="replace") as stream:
        for line in stream:
            if re.match(r"^\s*[+-]?(?:\d|\.\d)", line):
                break
            match = re.match(
                r"^[\s#!;%]*(element\.symbol|absorber|element\.edge|absorption edge|edge)\s*[:=]\s*([A-Za-z0-9₁₂₃]+)\s*$",
                line,
                re.I,
            )
            if match:
                key = keys[match[1].lower()]
                value = edge_name(match[2]) if key == "edge" else match[2].capitalize()
                if key in values and values[key] != value:
                    raise ValueError(f"{path}: conflicting {key} metadata")
                values[key] = value
    return values

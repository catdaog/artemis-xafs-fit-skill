"""Read labelled scan tables, retaining acquired coordinates and channel definitions."""

import csv
from pathlib import Path
import re

import numpy as np


ALIASES = {
    "energy": "energy",
    "energyev": "energy",
    "energykev": "energy",
    "e": "energy",
    "ev": "energy",
    "k": "k",
    "ka1": "k",
    "chi": "chi",
    "chik": "chi",
    "norm": "mu",
    "normalizedmu": "mu",
    "mu": "mu",
    "mue": "mu",
    "xmu": "mu",
    "mutrans": "mu",
    "mutransmission": "mu",
    "muref": "reference",
    "reference": "reference",
    "referenceabsorption": "reference",
    "i0": "i0",
    "io": "i0",
    "itrans": "it",
    "it": "it",
    "if": "if",
    "ifluor": "if",
    "iref": "iref",
}
ROLES = ("sample", "reference", "standard", "unknown")
EXTENSIONS = {
    ".csv",
    ".tsv",
    ".txt",
    ".dat",
    ".xmu",
    ".chi",
    ".xdi",
    ".asc",
    ".xy",
    ".nor",
    ".prj",
    ".fpj",
    ".dpj",
    ".cif",
    ".inp",
}


def gap_intervals(axis):
    """Find isolated gaps relative to adjacent scan steps, allowing variable-step regions."""
    steps = np.diff(axis)
    neighbours = np.maximum(np.r_[steps[1], steps[:-1]], np.r_[steps[1:], steps[-2]])
    return np.flatnonzero(steps > 8 * neighbours)


def fields(line):
    if "," in line:
        return next(csv.reader([line], skipinitialspace=True))
    return line.split()


def channel(label):
    return ALIASES.get(
        re.sub(r"[^a-z0-9]", "", label.lower().replace("μ", "mu").replace("χ", "chi"))
    )


def read_table(path):
    headers, metadata, xdi, rows = [], {}, {}, []
    with Path(path).open(encoding="utf-8-sig", errors="replace") as stream:
        for n, line in enumerate(stream, 1):
            stripped = line.strip()
            if not stripped:
                continue
            comment = stripped[0] in "#!;%"
            raw = stripped.lstrip("#!;% ").strip()
            pair = re.match(r"^([\w. -]+?)\s*[:=]\s*(.+)$", raw)
            if pair and (comment or not rows):
                key, value = pair.groups()
                key = key.lower().strip()
                if re.fullmatch(r"column\.\d+", key):
                    xdi[int(key.split(".")[1])] = value.strip()
                else:
                    metadata[key] = value.strip()
                continue
            cells = fields(raw)
            if comment:
                if not rows and any(channel(v) for v in cells):
                    headers = cells
                continue
            try:
                numbers = [float(v) for v in cells]
            except ValueError:
                if not rows:
                    if any(channel(v) for v in cells):
                        headers = cells
                    continue
                raise ValueError(
                    f"Non-numeric scan row {n}; check format or trailing records"
                )
            if rows and len(numbers) != len(rows[0]):
                raise ValueError(f"Column count changes at row {n}")
            rows.append(numbers)
    if len(rows) < 3 or len(rows[0]) < 2:
        raise ValueError("At least three numeric rows and two columns required")
    if xdi:
        headers = [xdi.get(i, "") for i in range(1, len(rows[0]) + 1)]
    if len(headers) != len(rows[0]):
        headers = [""] * len(rows[0])
    return np.asarray(rows, dtype=float), headers, metadata


def infer(path, labels, meta):
    columns, units, reasons = {}, None, []
    candidates = {}
    for i, title in enumerate(labels, 1):
        tokens = title.split()
        key = channel(title) or (channel(tokens[0]) if tokens else None)
        if key:
            candidates.setdefault(key, []).append(i)
            if key == "energy":
                if "kev" in title.lower():
                    units = "keV"
                elif "ev" in title.lower():
                    units = "eV"
    for key, values in candidates.items():
        if len(values) == 1:
            columns[key] = values[0]
        else:
            reasons.append(f"Multiple {key} columns: select a column")
    if not columns and Path(path).suffix.lower() in (".chi", ".xmu"):
        columns = (
            {"k": 1, "chi": 2}
            if Path(path).suffix.lower() == ".chi"
            else {"energy": 1, "mu": 2}
        )
        reasons.append(
            "Column suggestion from file extension; confirm format and units"
        )
    declared_unit = next(
        (
            meta[k].strip().lower()
            for k in (
                "energy.unit",
                "energy units",
                "energy unit",
                "energy_unit",
                "energy_units",
            )
            if k in meta
        ),
        None,
    )
    if not units and declared_unit in ("ev", "kev"):
        units = "keV" if declared_unit == "kev" else "eV"
    group = meta.get("group", meta.get("sample.name", meta.get("sample", "")))
    conditions = [
        meta[k] for k in ("state", "scan.state", "sample.state") if meta.get(k)
    ]
    for k in (
        "potential",
        "potential_v",
        "electrode.potential",
        "sample.potential",
        "temperature",
        "sample.temperature",
        "gas",
        "polarization",
    ):
        if meta.get(k):
            conditions.append(f"{k}={meta[k]}")
    role = meta.get("role", "unknown").lower()
    if role not in ROLES:
        role = "unknown"
    return dict(
        group=group,
        role=role,
        columns=columns,
        unit=units,
        shift_eV=0.0,
        state=", ".join(dict.fromkeys(conditions)),
        batch=meta.get("batch", meta.get("scan.batch", "")),
        absorber=meta.get("element.symbol", meta.get("absorber", "")),
        edge=meta.get("element.edge", meta.get("edge", "")),
        included=True,
        input_kweight=0,
    ), reasons


def signals(table, settings):
    c = settings["columns"]
    if any(
        k not in set(ALIASES.values())
        or type(i) is not int
        or not 1 <= i <= table.shape[1]
        for k, i in c.items()
    ):
        raise ValueError(
            "Column mappings use a known channel and a positive 1-based column index"
        )
    if len(set(c.values())) != len(c):
        raise ValueError("A source column has multiple channel assignments")

    def col(key):
        return table[:, c[key] - 1]

    reference = None
    if "energy" in c:
        if settings.get("unit") not in ("keV", "eV"):
            raise ValueError("Specify whether the energy column is eV or keV")
        x = (
            col("energy") * (1000 if settings["unit"] == "keV" else 1)
            + settings["shift_eV"]
        )
        kind = "energy"
        with np.errstate(divide="ignore", invalid="ignore"):
            if "mu" in c:
                y = col("mu")
            elif {"it", "if", "i0"} <= c.keys():
                raise ValueError(
                    "Transmission and fluorescence both available; select the intended channels"
                )
            elif {"it", "i0"} <= c.keys():
                y = np.log(col("i0") / col("it"))
            elif {"if", "i0"} <= c.keys():
                y = col("if") / col("i0")
            else:
                raise ValueError("Map mu or a measured intensity pair")
            if "reference" in c:
                reference = col("reference")
            elif {"it", "iref"} <= c.keys():
                reference = np.log(col("it") / col("iref"))
        for name in ("i0", "it", "iref"):
            if name in c and np.any(col(name) <= 0):
                raise ValueError(f"Nonpositive {name} counts; inspect the source scan")
    elif {"k", "chi"} <= c.keys():
        x, y, kind = col("k"), col("chi"), "k"
        w = settings.get("input_kweight", 0)
        if type(w) is not int or w not in (0, 1, 2, 3):
            raise ValueError("input_kweight must be 0, 1, 2 or 3")
        if w:
            positive = x > 0
            x, y = x[positive], y[positive] / x[positive] ** w
    else:
        raise ValueError("Map energy and absorption channels, or k and chi")
    if (
        len(x) < 3
        or not np.isfinite(x).all()
        or not np.isfinite(y).all()
        or (reference is not None and not np.isfinite(reference).all())
    ):
        raise ValueError("Insufficient or nonfinite points in selected channels")
    if not np.all(np.diff(x) > 0):
        raise ValueError(
            "Coordinates must increase strictly; inspect repeated or reverse scans"
        )
    return x, y, reference, kind


def roughness(y):
    second = np.diff(y, n=2)
    return (
        float(1.4826 * np.median(np.abs(second - np.median(second))) / np.sqrt(6))
        if len(second)
        else None
    )


def diagnostics(x, y, kind):
    tail = max(5, len(x) // 5)
    # Compare each interior point with its two neighbours on the measured grid.
    baseline = y[:-2] + (y[2:] - y[:-2]) * (x[1:-1] - x[:-2]) / (x[2:] - x[:-2])
    deviations = np.abs(y[1:-1] - baseline)
    scale = max(float(np.median(deviations)) * 1.4826, float(np.ptp(y)) * 1e-8, 1e-14)
    spikes = np.flatnonzero(
        (deviations > 10 * scale) & ((y[1:-1] - y[:-2]) * (y[2:] - y[1:-1]) < 0)
    )
    out = {
        "points": len(x),
        "range": [float(x[0]), float(x[-1])],
        "candidate_spikes": x[spikes + 1][:25].tolist(),
        "candidate_spike_count": len(spikes),
        "tail_interval": [float(x[max(0, len(x) - tail)]), float(x[-1])],
    }
    if kind == "k":
        out["high_k_roughness_chi"] = roughness(y[-tail:])
    else:
        edge_count = max(2, len(x) // 10)
        out["edge_step_screen"] = float(
            np.median(y[-edge_count:]) - np.median(y[:edge_count])
        )
        out["high_energy_roughness_mu"] = roughness(y[-tail:])
    return out


def feature(x, y, window):
    sel = (x >= window[0]) & (x <= window[1])
    if sel.sum() < 5:
        raise ValueError(
            "Reviewed reference feature window needs at least five measured points"
        )
    axis, signal = x[sel], y[sel]
    idx = int(np.argmax(np.gradient(signal, axis)))
    if idx in (0, len(axis) - 1):
        raise ValueError(
            "Reference derivative maximum touches the selected window boundary"
        )
    return float(axis[idx])

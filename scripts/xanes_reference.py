"""Compare calibrated experimental near-edge spectra on common measured support."""

import itertools
from pathlib import Path

import numpy as np
from scan_io import feature, gap_intervals
from xafs_state import save_json
from review_view import render


def interval(axis, limits):
    if (
        len(limits) != 2
        or not np.isfinite(limits).all()
        or limits[0] >= limits[1]
        or limits[0] < axis[0]
        or limits[1] > axis[-1]
    ):
        raise ValueError(
            "Analysis window is outside measured support or has invalid bounds"
        )
    mask = (axis >= limits[0]) & (axis <= limits[1])
    if mask.sum() < 3:
        raise ValueError("Too few measured points inside an analysis window")
    return mask


def normalized(x, y, spec):
    norm = spec["normalization"]
    if norm == "already_normalized":
        return y
    origin = float(spec["e0_eV"])
    pre = interval(x, norm["pre_eV"])
    post = interval(x, norm["post_eV"])
    if norm["pre_eV"][1] >= origin or norm["post_eV"][0] <= origin:
        raise ValueError("Normalization windows must flank the measured E0")
    dx = x - origin
    before = np.polyfit(dx[pre], y[pre], 1)
    after = np.polyfit(dx[post], y[post], 1)
    step = after[1] - before[1]
    if not np.isfinite(step) or step <= 0:
        raise ValueError("Nonpositive fitted edge step; review normalization windows")
    return (y - np.polyval(before, dx)) / step


def mixture(matrix, y):
    from scipy.optimize import minimize

    count = matrix.shape[1]
    if len(y) <= count or (
        count > 1 and np.linalg.matrix_rank(matrix[:, 1:] - matrix[:, [0]]) < count - 1
    ):
        raise ValueError(
            "Selected references are insufficiently independent on this window"
        )

    def objective(w):
        r = matrix @ w - y
        return r @ r

    if count == 1:
        return np.ones(1)
    fit = minimize(
        objective,
        np.full(count, 1 / count),
        jac=lambda w: 2 * matrix.T @ (matrix @ w - y),
        method="SLSQP",
        bounds=[(0, 1)] * count,
        constraints=[
            dict(type="eq", fun=lambda w: w.sum() - 1, jac=lambda w: np.ones(count))
        ],
        options={"ftol": 1e-12, "maxiter": 500},
    )
    if not fit.success:
        raise ValueError("Reference mixture did not converge: " + fit.message)
    return fit.x


def compare(session, spec, output):
    from scan_review import load_signals

    if not str(spec.get("calibration_basis", "")).strip():
        raise ValueError("Document the common experimental energy calibration")
    target = spec["target"]
    refs = spec["references"]
    ids = [target, *refs]
    if not refs or len(set(ids)) != len(ids):
        raise ValueError("Select one target and distinct reference scan IDs")
    lookup = {r["id"]: r for r in session["rows"]}
    for key in ("edge", "absorber"):
        values = {lookup[i]["settings"][key].strip().lower() for i in ids}
        if len(values) != 1 or "" in values:
            raise ValueError("Confirm a common " + key + " in the inventory")
    spectra = {}
    metrics = {}
    for i in ids:
        x, y, _, kind = load_signals(session, lookup[i])
        if kind != "energy":
            raise ValueError("Experimental XANES comparison requires energy spectra")
        y = normalized(x, y, spec)
        spectra[i] = (x, y)
        metrics[i] = {}
        if "edge_window_eV" in spec:
            metrics[i]["derivative_feature_eV"] = feature(x, y, spec["edge_window_eV"])
        if "white_line_window_eV" in spec:
            mask = interval(x, spec["white_line_window_eV"])
            idx = np.flatnonzero(mask)[np.argmax(y[mask])]
            metrics[i].update(
                white_line_eV=float(x[idx]), white_line_height=float(y[idx])
            )
    tx, ty = spectra[target]
    left = max(s[0][0] for s in spectra.values())
    right = min(s[0][-1] for s in spectra.values())
    keep = (tx >= left) & (tx <= right)
    grid = tx[keep]
    data = ty[keep]
    if len(grid) < 5:
        raise ValueError("Insufficient measured overlap for reference comparison")
    for x, _ in spectra.values():
        for i in gap_intervals(x):
            if np.any((grid > x[i]) & (grid < x[i + 1])):
                raise ValueError("Interpolation would span a large unmeasured gap")
    matrix = np.column_stack([np.interp(grid, *spectra[i]) for i in refs])
    rows = []
    exports = []
    if spec.get("lcf"):
        windows = spec["fit_windows_eV"]
        subsets = spec.get("reference_sets", [refs])
        if not windows or not subsets:
            raise ValueError("LCF needs at least one fit window and one reference set")
        for window, subset in itertools.product(windows, subsets):
            if not subset or len(set(subset)) != len(subset) or set(subset) - set(refs):
                raise ValueError("Unknown or duplicate reference in candidate set")
            mask = interval(grid, window)
            design = matrix[:, [refs.index(i) for i in subset]][mask]
            try:
                weights = mixture(design, data[mask])
            except ValueError as exc:
                rows.append(
                    dict(
                        window_eV=window,
                        references=subset,
                        status="unresolved",
                        reason=str(exc),
                    )
                )
                continue
            fitted = design @ weights
            residual = data[mask] - fitted
            rows.append(
                dict(
                    window_eV=window,
                    references=subset,
                    status="calculated",
                    weights=dict(zip(subset, weights.tolist())),
                    rmse=float(np.sqrt(np.mean(residual**2))),
                    points=int(mask.sum()),
                )
            )
            exports.append(
                (
                    f"mixture_{len(rows)}.csv",
                    np.column_stack([grid[mask], data[mask], fitted, residual]),
                )
            )
    result = {
        "status": "review_required",
        "metrics": metrics,
        "fits": rows,
        "settings": spec,
        "source_sha256": {i: lookup[i]["sha256"] for i in ids},
        "session_revision": session["revision"],
        "input_settings": {i: lookup[i]["settings"] for i in ids},
        "interpretation": "Weights are conditional on chosen measured references, normalization and window.",
    }
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    np.savetxt(
        output / "overlay.csv",
        np.column_stack([grid, data, matrix]),
        delimiter=",",
        header=",".join(["energy_eV", *ids]),
        comments="",
    )
    for name, arr in exports:
        np.savetxt(
            output / name,
            arr,
            delimiter=",",
            header="energy_eV,data,fit,residual",
            comments="",
        )
    traces = []
    for i, y in zip(ids, [data, *matrix.T]):
        traces.append(
            {
                "id": i,
                "path": lookup[i]["path"],
                "kind": "energy",
                "preview": {"x": grid.tolist(), "data": y.tolist()},
            }
        )
    for name, arr in exports:
        traces.append(
            {
                "id": name,
                "path": name,
                "kind": "energy",
                "preview": {
                    "x": arr[:, 0].tolist(),
                    "fit": arr[:, 2].tolist(),
                    "residual": arr[:, 3].tolist(),
                },
            }
        )
    render({"mode": "overlay", "rows": traces}, output / "reference_review.html")
    save_json(output / "reference_comparison.json", result)
    return result

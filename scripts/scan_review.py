"""Inventory, correct, review and merge XAFS scans in a persistent local workspace."""

import argparse
import json
import math
from pathlib import Path
import sys
from uuid import uuid4

import numpy as np
from scan_io import (
    EXTENSIONS,
    ROLES,
    diagnostics,
    feature,
    gap_intervals,
    infer,
    read_table,
    signals,
)
from xafs_state import file_hash, locked, read_json, save_json, signature

DOCUMENTS = {
    ".prj": "Athena project",
    ".dpj": "Artemis serialization",
    ".fpj": "Artemis project",
    ".cif": "crystal structure",
    ".inp": "calculation input",
    ".h5": "HDF5 container; supply named numerical channels or a beamline table export",
    ".hdf5": "HDF5 container; supply named numerical channels or a beamline table export",
    ".nxs": "NeXus container; supply named numerical channels or a beamline table export",
}
SETTINGS = {
    "group",
    "role",
    "columns",
    "unit",
    "shift_eV",
    "state",
    "batch",
    "absorber",
    "edge",
    "included",
    "input_kweight",
}


def scan_path(session, row):
    return Path(session["source"]) / row["path"]


def load_signals(session, row):
    path = scan_path(session, row)
    if file_hash(path) != row["sha256"]:
        raise ValueError(f"{row['path']} changed on disk; refresh the inventory")
    return signals(read_table(path)[0], row["settings"])


def examine(session, row):
    try:
        x, y, ref, kind = load_signals(session, row)
        row.update(
            kind=kind,
            qc=diagnostics(x, y, kind),
            reference_channel=ref is not None,
            issue=None,
        )
        stride = max(1, math.ceil(len(x) / 1000))
        ix = np.unique(np.r_[np.arange(0, len(x), stride), len(x) - 1])
        row["preview"] = {"x": x[ix].tolist(), "data": y[ix].tolist()}
        if ref is not None:
            row["preview"]["reference"] = ref[ix].tolist()
    except (ValueError, OSError) as exc:
        row.update(
            issue=str(exc), kind=None, preview={}, qc={}, reference_channel=False
        )


def inventory(source, destination, previous=None):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not source.is_dir() or source == destination:
        raise ValueError("Choose a scan directory and a separate session directory")
    session = previous or {
        "source": str(source),
        "session_id": uuid4().hex,
        "revision": 0,
        "rows": [],
        "products": {},
        "history": [],
    }
    old = {r["path"]: r for r in session["rows"]}
    rows = []
    for path in sorted(source.rglob("*")):
        if (
            not path.is_file()
            or destination in path.parents
            or any(p.startswith(".") for p in path.relative_to(source).parts)
        ):
            continue
        ext = path.suffix.lower()
        if (
            ext not in EXTENSIONS
            and ext not in DOCUMENTS
            and not ext[1:].isdigit()
            and ext
        ):
            continue
        relative = path.relative_to(source).as_posix()
        checksum = file_hash(path)
        prior = old.get(relative)
        if prior and prior["sha256"] == checksum:
            rows.append(prior)
            continue
        row = {"id": signature(relative)[:16], "path": relative, "sha256": checksum}
        if ext in DOCUMENTS:
            row.update(document=DOCUMENTS[ext])
        else:
            try:
                _, labels, meta = read_table(path)
                config, notes = infer(path, labels, meta)
                row.update(
                    labels=labels,
                    evidence=notes or ["channel labels and file metadata"],
                    settings=config,
                    metadata=meta,
                )
            except (ValueError, OSError) as exc:
                row.update(
                    labels=[],
                    evidence=[str(exc)],
                    settings=infer(path, [], {})[0],
                    metadata={},
                )
            if prior:
                row["evidence"].append(
                    "Source changed; column and grouping suggestions were rebuilt"
                )
            examine(session, row)
        rows.append(row)
    session["rows"] = rows
    return session


def members(session, group):
    return [
        r
        for r in session["rows"]
        if r.get("settings", {}).get("group") == group and r["settings"]["included"]
    ]


def group_key(session, group):
    return signature(
        [(r["id"], r["sha256"], r["settings"]) for r in members(session, group)]
    )


def commit_session(session, folder, changes):
    from review_view import scan_view

    session["revision"] += 1
    stale = []
    for group, product in session["products"].items():
        product["current"] = product["group_key"] == group_key(session, group)
        if not product["current"]:
            stale.append(group)
    lookup = {r["id"]: r for r in session["rows"] if "settings" in r}
    for path, record in session.get("comparisons", {}).items():
        record["current"] = all(
            i in lookup
            and signature([lookup[i]["sha256"], lookup[i]["settings"]]) == value
            for i, value in record["dependencies"].items()
        )
        if not record["current"]:
            stale.append(path)
    for group, assessment in session.get("assessments", {}).items():
        assessment["current"] = assessment["group_key"] == group_key(session, group)
    session["history"].append(
        {"revision": session["revision"], "changes": changes, "stale_groups": stale}
    )
    save_json(folder / "session.json", session)
    scan_view(session, folder / "review.html")


def edit(session, patch):
    if "session_id" in patch and patch["session_id"] != session.get("session_id"):
        raise ValueError("These edits belong to another scan session")
    if patch.get("revision") != session["revision"]:
        raise ValueError(
            "The inventory has changed; inspect its current revision before editing"
        )
    rows = {r["id"]: r for r in session["rows"] if "settings" in r}
    changes = []
    for update in patch["edits"]:
        row = rows.get(update["id"])
        if row is None:
            raise ValueError(f"Unknown scan id {update['id']}")
        values = update["set"]
        if not isinstance(values, dict) or set(values) - SETTINGS:
            raise ValueError("Unknown scan setting")
        settings = {**row["settings"], **values}
        if settings["role"] not in ROLES or type(settings["included"]) is not bool:
            raise ValueError("Invalid role or inclusion setting")
        if not all(
            isinstance(settings[k], str)
            for k in ("group", "state", "batch", "absorber", "edge")
        ):
            raise ValueError("Group and acquisition metadata must be text")
        if not math.isfinite(settings["shift_eV"]) or not isinstance(
            settings["columns"], dict
        ):
            raise ValueError("Invalid shift or column mapping")
        if settings["unit"] not in ("eV", "keV", None):
            raise ValueError("Energy unit must be eV or keV")
        diff = {
            k: [row["settings"][k], v]
            for k, v in values.items()
            if row["settings"][k] != v
        }
        if diff:
            row["settings"] = settings
            row["evidence"].append(
                "Reviewed correction, revision " + str(session["revision"] + 1)
            )
            examine(session, row)
            changes.append({"id": row["id"], "file": row["path"], "changed": diff})
    return changes


def group_data(session, group, aligned, reference_window):
    rows = members(session, group)
    if not group.strip() or len(rows) < 2:
        raise ValueError(
            "Select a named group containing at least two included repeats"
        )
    for key in ("role", "state", "batch", "absorber", "edge"):
        if len({r["settings"][key].strip().casefold() for r in rows}) > 1:
            raise ValueError(f"Group has different {key} values; review the grouping")
    if any(r["issue"] for r in rows):
        raise ValueError("Resolve flagged input or column problems before merging")
    if any(r["kind"] != rows[0]["kind"] for r in rows):
        raise ValueError("Group contains different coordinate types")
    if not aligned and reference_window is None:
        raise ValueError(
            "Supply a reviewed --reference-window or confirm prior alignment with --aligned"
        )
    if aligned and reference_window:
        raise ValueError("Choose one alignment basis for this merge")
    scans = [load_signals(session, r) for r in rows]
    shifts = [0.0] * len(scans)
    if reference_window:
        if any(ref is None or kind != "energy" for _, _, ref, kind in scans):
            raise ValueError(
                "Every selected scan needs a simultaneous reference spectrum"
            )
        peaks = [feature(x, ref, reference_window) for x, _, ref, _ in scans]
        shifts = [peaks[0] - p for p in peaks]
    axes = [a[0] + shift for a, shift in zip(scans, shifts)]
    lower, upper = max(a[0] for a in axes), min(a[-1] for a in axes)
    grid = axes[0][(axes[0] >= lower) & (axes[0] <= upper)]
    if len(grid) < 3:
        raise ValueError("Insufficient common measured support")
    for a in axes:
        for i in gap_intervals(a):
            if np.any((grid > a[i]) & (grid < a[i + 1])):
                raise ValueError(
                    "Merge would interpolate across a large gap; review scan segmentation"
                )
    values = np.array([np.interp(grid, a, s[1]) for a, s in zip(axes, scans)])
    return rows, grid, values, shifts


def assess(session, group, aligned=False, reference_window=None):
    rows, grid, values, shifts = group_data(session, group, aligned, reference_window)
    average = values.mean(axis=0)
    result = {
        "group": group,
        "group_key": group_key(session, group),
        "current": True,
        "common_support": [float(grid[0]), float(grid[-1])],
        "reference_window_eV": reference_window,
        "prior_alignment_confirmed": aligned,
        "scans": [],
    }
    for row, curve, shift in zip(rows, values, shifts):
        result["scans"].append(
            {
                "id": row["id"],
                "file": row["path"],
                "relative_shift_eV": shift,
                "rms_from_group_mean": float(np.sqrt(np.mean((curve - average) ** 2))),
                "candidate_spike_count": row["qc"]["candidate_spike_count"],
            }
        )
    if rows[0]["kind"] == "k":
        bins = []
        for low in np.arange(np.floor(grid[0]), grid[-1], 1.0):
            use = (grid >= low) & (grid < low + 1)
            if use.sum() < 5:
                continue
            noise = float(np.sqrt(np.mean(values[:, use].var(axis=0, ddof=1))))
            signal = float(np.sqrt(np.mean(average[use] ** 2)))
            bins.append(
                {
                    "k_interval": [float(grid[use][0]), float(grid[use][-1])],
                    "rms_mean_chi": signal,
                    "rms_repeat_sd": noise,
                    "ratio": signal / noise if noise > 0 else None,
                }
            )
        result["repeat_signal_noise_by_k"] = bins
    result["recommendation"] = (
        "Review flagged deviations on the overlay before combining"
        if any(s["candidate_spike_count"] for s in result["scans"])
        else "Comparable group metadata and common support; inspect the overlay before combining"
    )
    return result


def merge(session, folder, group, aligned=False, reference_window=None):
    rows, grid, values, shifts = group_data(session, group, aligned, reference_window)
    key = group_key(session, group)
    record = {
        "group": group,
        "group_key": key,
        "reference_window_eV": reference_window,
        "prior_alignment_confirmed": aligned,
        "ids": [r["id"] for r in rows],
        "applied_relative_shifts_eV": shifts,
        "current": True,
    }
    path = folder / "merges" / f"{signature(record)[:24]}.csv"
    path.parent.mkdir(exist_ok=True)
    import io
    from xafs_state import atomic_text

    out = io.StringIO()
    header = (
        "energy_eV,mu_mean,mu_sd,n"
        if rows[0]["kind"] == "energy"
        else "k_A^-1,chi_mean,chi_sd,n"
    )
    np.savetxt(
        out,
        np.column_stack(
            [
                grid,
                values.mean(axis=0),
                values.std(axis=0, ddof=1),
                np.full(len(grid), len(rows)),
            ]
        ),
        delimiter=",",
        header=header,
        comments="",
        fmt=["%.12g", "%.12g", "%.12g", "%d"],
    )
    atomic_text(path, out.getvalue())
    record.update(file=str(path.relative_to(folder)), sha256=file_hash(path))
    session["products"][group] = record
    return record


def summary(session):
    def brief(r):
        settings = r.get("settings", {})
        return {
            "id": r["id"],
            "file": r["path"],
            "role": settings.get("role", r.get("document")),
            "group": settings.get("group"),
            "columns": settings.get("columns"),
            "review": r.get("issue")
            or (
                "identify group or role"
                if settings and (not settings["group"] or settings["role"] == "unknown")
                else None
            ),
            "evidence": r.get("evidence", []),
            "metrics": r.get("qc", {}),
        }

    rows = sorted(map(brief, session["rows"]), key=lambda r: not bool(r["review"]))
    groups = sorted(
        {
            r["settings"]["group"]
            for r in session["rows"]
            if r.get("settings", {}).get("group")
        }
    )
    return {
        "revision": session["revision"],
        "files": rows,
        "merges": session["products"],
        "candidate_repeat_groups": [g for g in groups if len(members(session, g)) >= 2],
        "group_assessments": session.get("assessments", {}),
        "reference_comparisons": session.get("comparisons", {}),
        "latest_change": session["history"][-1] if session["history"] else {},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="op", required=True)
    p = commands.add_parser("inspect")
    p.add_argument("source", type=Path)
    for cmd in ("refresh", "show", "edit", "assess", "merge", "compare"):
        commands.add_parser(cmd)
    for sub in commands.choices.values():
        sub.add_argument("--session", required=True, type=Path)
    commands.choices["edit"].add_argument("--patch", type=Path, required=True)
    cmp = commands.choices["compare"]
    cmp.add_argument("--spec", type=Path, required=True)
    cmp.add_argument("--output", type=Path, required=True)
    for op in ("assess", "merge"):
        m = commands.choices[op]
        m.add_argument("--group", required=True)
        m.add_argument("--aligned", action="store_true")
        m.add_argument("--reference-window", nargs=2, type=float)
    args = parser.parse_args()
    folder = args.session.resolve()
    if args.op == "inspect":
        if folder.exists():
            parser.error(
                "Choose a new session folder; use refresh for an existing session"
            )
        folder.mkdir(parents=True)
    with locked(folder):
        if args.op == "inspect":
            session = inventory(args.source, folder)
            changes = ["Initial file inventory"]
        else:
            session = read_json(folder / "session.json")
            if args.op == "show":
                print(json.dumps(summary(session), ensure_ascii=False, indent=2))
                return
            if args.op == "compare":
                from xanes_reference import compare

                report = compare(session, read_json(args.spec), args.output)
                destination = str(args.output.resolve())
                session.setdefault("comparisons", {})[destination] = {
                    "dependencies": {
                        i: signature([sha, report["input_settings"][i]])
                        for i, sha in report["source_sha256"].items()
                    },
                    "current": True,
                }
                commit_session(session, folder, [{"reference_comparison": destination}])
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return
            if args.op == "refresh":
                session = inventory(session["source"], folder, session)
                changes = ["Rescanned sources and verified input hashes"]
            elif args.op == "edit":
                changes = edit(session, read_json(args.patch))
            elif args.op == "assess":
                assessment = assess(
                    session, args.group, args.aligned, args.reference_window
                )
                session.setdefault("assessments", {})[args.group] = assessment
                changes = [{"assessed_group": args.group}]
            else:
                changes = [
                    merge(
                        session, folder, args.group, args.aligned, args.reference_window
                    )
                ]
        commit_session(session, folder, changes)
        print(json.dumps(summary(session), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(str(exc))

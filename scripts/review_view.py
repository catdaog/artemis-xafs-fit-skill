"""Write offline scan or fit views and apply explicit fit-window edits."""

import argparse
import csv
import json
import math
from pathlib import Path
import re

from xafs_state import atomic_text, file_hash, read_json, save_json


def render(payload, destination):
    template = Path(__file__).with_name("review_view.html").read_text(encoding="utf-8")
    encoded = json.dumps(payload, ensure_ascii=True, allow_nan=False).replace(
        "<", r"\u003c"
    )
    page, count = re.subn(r"/\*REVIEW_PAYLOAD\*/\s*null", lambda _: encoded, template)
    if count != 1:
        raise ValueError("Invalid review template data placeholder")
    atomic_text(destination, page)


def scan_view(session, destination):
    rows = []
    for row in session["rows"]:
        if "settings" in row:
            rows.append(
                {
                    key: row.get(key)
                    for key in (
                        "id",
                        "path",
                        "settings",
                        "issue",
                        "evidence",
                        "qc",
                        "preview",
                        "kind",
                        "labels",
                    )
                }
            )
    rows.sort(
        key=lambda r: (
            not bool(
                r["issue"]
                or r["settings"]["role"] == "unknown"
                or not r["settings"]["group"]
            )
        )
    )
    render(
        {
            "mode": "scan",
            "revision": session["revision"],
            "session_id": session.get("session_id"),
            "rows": rows,
            "products": session["products"],
            "assessments": session.get("assessments", {}),
            "comparisons": session.get("comparisons", {}),
            "changes": session["history"][-1],
        },
        destination,
    )


def fit_view(config_path, item_id, folder, out, weight=2):
    from check_project import numeric

    config = read_json(config_path)
    item = next(
        x for x in [config["standard"], *config["samples"]] if x["id"] == item_id
    )
    if weight not in (1, 2, 3):
        raise ValueError("Export weight must be 1, 2 or 3")
    workflow = folder / "fit_result.json"
    executed = read_json(workflow) if workflow.is_file() else {}
    if executed and executed.get("sample") != item_id:
        raise ValueError("The executed fit belongs to a different sample")
    table = folder / "fit_parameters.tsv"
    if table.is_file():
        with table.open(encoding="utf-8-sig", newline="") as f:
            samples = {r["sample"] for r in csv.DictReader(f, delimiter="\t")}
        if samples != {item_id}:
            raise ValueError("Parameter table does not match the selected sample")
    rows = []
    for axis, names in [
        ("k", [f"k{weight}_data_fit.csv", f"fit_k{weight}.dat"]),
        ("R", [f"R{weight}_data_fit.csv", f"fit_r{weight}_mag.dat"]),
    ]:
        path = next((folder / n for n in names if (folder / n).is_file()), None)
        if path is None:
            raise ValueError(f"Missing {axis}-space exports for weight {weight}")
        data = numeric(path)
        if any(len(row) < 4 for row in data):
            raise ValueError("Export needs coordinate, data, fit and residual columns")
        rows.append(
            {
                "id": axis,
                "path": path.name,
                "kind": axis,
                "preview": dict(
                    zip(
                        ("x", "data", "fit", "residual"),
                        map(list, zip(*(r[:4] for r in data))),
                    )
                ),
            }
        )
    defaults = {"kmin": 3, "kmax": 12, "rmin": 1, "rmax": 2.5}
    windows = {k: item.get(k, v) for k, v in defaults.items()}
    if executed.get("fit_windows") and any(
        not math.isclose(windows[k], executed["fit_windows"][k], abs_tol=1e-6)
        for k in windows
    ):
        raise ValueError("Use the configuration matching the executed fit windows")
    render(
        {
            "mode": "fit",
            "sample": item_id,
            "config_hash": file_hash(config_path),
            "windows": windows,
            "export_weight": weight,
            "rows": rows,
        },
        out,
    )


def apply_window(config_path, patch, output):
    cfg = read_json(config_path)
    if file_hash(config_path) != patch.get("config_hash"):
        raise ValueError("Configuration changed; regenerate the preview")
    item = next(
        (
            i
            for i in [cfg["standard"], *cfg["samples"]]
            if i["id"] == patch.get("sample")
        ),
        None,
    )
    if item is None:
        raise ValueError("Unknown fit dataset")
    windows = patch.get("windows", {})
    if set(windows) != {"kmin", "kmax", "rmin", "rmax"} or not all(
        type(v) in (float, int) and math.isfinite(v) for v in windows.values()
    ):
        raise ValueError("Expected four finite k/R window limits")
    if (
        not 0 <= windows["kmin"] < windows["kmax"]
        or not 0 <= windows["rmin"] < windows["rmax"]
    ):
        raise ValueError("Invalid k or R window")
    if output.exists():
        raise ValueError("Choose a new configuration filename")
    item.update(windows)
    if output.resolve().parent != config_path.resolve().parent:
        for record in [cfg["standard"], *cfg["samples"]]:
            for key in ("data", "feff"):
                record[key] = str((config_path.parent / record[key]).resolve())
    save_json(output, cfg)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="op", required=True)
    v = sub.add_parser("fit")
    v.add_argument("config", type=Path)
    v.add_argument("--sample", required=True)
    v.add_argument("--folder", required=True, type=Path)
    v.add_argument("--weight", type=int, default=2)
    a = sub.add_parser("apply-window")
    a.add_argument("config", type=Path)
    a.add_argument("--patch", required=True, type=Path)
    for s in (v, a):
        s.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.output.exists():
        p.error("Choose a new output file")
    if args.op == "fit":
        fit_view(args.config, args.sample, args.folder, args.output, args.weight)
    else:
        apply_window(args.config, read_json(args.patch), args.output)

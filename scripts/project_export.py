"""List executed Artemis snapshots and export their saved fit curves through Demeter."""

import argparse
import csv
import json
from pathlib import Path
import re
import tempfile
import zipfile

from check_project import numeric, structural_check
from demeter_runtime import run
from xafs_state import file_hash, read_json, save_json


def flag(text, name):
    match = re.search(
        r"^" + name + r""":\s*['"]?(0|1|true|false)['"]?\s*$""", text, re.M | re.I
    )
    return None if not match else match[1].lower() in ("1", "true")


def snapshots(project):
    with zipfile.ZipFile(project) as archive:
        names = set(archive.namelist())
        if project.suffix.lower() == ".dpj":
            structural_check(project)
            order = [(1, "")]
        else:
            if "order" not in names:
                raise ValueError("Unrecognized Artemis project order")
            order = sorted(
                (int(i), "fits/" + key + "/")
                for i, key in re.findall(
                    r"^\s*(\d+):\s*([a-zA-Z0-9_-]+)\s*$",
                    archive.read("order").decode(),
                    re.M,
                )
            )
        result = []
        for number, prefix in order:
            if prefix + "fit.yaml" not in names:
                continue
            yaml = (
                archive.read(prefix + "fit.yaml")
                .decode(errors="replace")
                .replace("\r", "")
            )
            executed = (
                flag(yaml, "fitted") is True
                and flag(yaml, "fit_performed") is not False
            )
            result.append({"number": number, "prefix": prefix, "executed": executed})
        return result


def export(
    project,
    output,
    number=None,
    dataset=None,
    weights=(1, 2, 3),
    space="both",
    root=None,
):
    project, output = Path(project).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError("Choose a new output directory for this export")
    if dataset is not None and (type(dataset) is not int or dataset < 1):
        raise ValueError("Choose a positive, 1-based dataset index")
    if (
        space not in ("k", "R", "both")
        or not weights
        or any(w not in (1, 2, 3) for w in weights)
    ):
        raise ValueError("Select k/R space and export weights from 1, 2, 3")
    records = snapshots(project)
    candidates = [r for r in records if r["executed"] and number in (None, r["number"])]
    if not candidates:
        raise ValueError("Selected project/snapshot contains no executed fit")
    chosen = candidates[-1]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="xe_", dir=output.parent) as scratch:
        staging = Path(scratch) / "result"
        staging.mkdir()
        result = _export_into(project, staging, chosen, dataset, weights, space, root)
        staging.rename(output)
        return result


def _export_into(project, output, chosen, dataset, weights, space, root):
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        folder = Path(temporary)
        dpj = project
        if chosen["prefix"]:
            dpj = folder / "snapshot.dpj"
            with (
                zipfile.ZipFile(project) as src,
                zipfile.ZipFile(dpj, "w", zipfile.ZIP_DEFLATED) as dst,
            ):
                total = 0
                for info in src.infolist():
                    name = info.filename.removeprefix(chosen["prefix"])
                    if name == info.filename or not re.fullmatch(
                        r"[A-Za-z0-9_.-]+", name
                    ):
                        continue
                    total += info.file_size
                    if total > 200_000_000:
                        raise ValueError("Oversized snapshot")
                    dst.writestr(name, src.read(info))
                if "FIT.SERIALIZATION" not in dst.namelist():
                    dst.writestr("FIT.SERIALIZATION", "")
        structural_check(dpj)
        run(
            Path(__file__).with_name("reload_project.pl"),
            [dpj, folder, *([dataset] if dataset else [])],
            folder,
            root,
        )
        report = read_json(folder / "reload.json")
        if not report.get("fitted"):
            raise ValueError("Reloaded fit has no executed state")
        files = {}
        for weight in weights:
            parts = []
            if space in ("k", "both"):
                parts.append((f"k{weight}", "k_A^-1"))
            if space in ("R", "both"):
                parts.extend(
                    (f"r{weight}_{part}", "R_A") for part in ("mag", "re", "im")
                )
            for name, axis in parts:
                rows = numeric(folder / (name + ".dat"))
                if any(len(r) < 4 for r in rows):
                    raise ValueError(f"Incomplete saved curves: {name}")
                target = output / (name + ".csv")
                with target.open("x", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    writer.writerow(
                        [
                            axis,
                            "data",
                            "fit",
                            "residual",
                            *[f"export_{i + 1}" for i in range(4, len(rows[0]))],
                        ]
                    )
                    writer.writerows(rows)
                files[target.name] = file_hash(target)
        result = dict(
            project_sha256=file_hash(project),
            snapshot=chosen["number"],
            dataset=report["dataset_index"],
            dataset_name=report["dataset_name"],
            fit_weights=report["fit_kweights"],
            export_weights=list(weights),
            files=files,
            method="Saved executed snapshot reloaded in Demeter; no refit",
        )
        save_json(output / "export.json", result)
        return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("project", type=Path)
    p.add_argument("--list", action="store_true")
    p.add_argument("--snapshot", type=int)
    p.add_argument("--dataset", type=int)
    p.add_argument("--space", choices=["k", "R", "both"], default="both")
    p.add_argument(
        "--weights", type=int, nargs="+", choices=[1, 2, 3], default=[1, 2, 3]
    )
    p.add_argument("--output", type=Path)
    p.add_argument("--demeter-root")
    a = p.parse_args()
    if not a.list and not a.output:
        p.error("--output required for export")
    result = (
        snapshots(a.project)
        if a.list
        else export(
            a.project,
            a.output,
            a.snapshot,
            a.dataset,
            sorted(set(a.weights)),
            a.space,
            a.demeter_root,
        )
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))

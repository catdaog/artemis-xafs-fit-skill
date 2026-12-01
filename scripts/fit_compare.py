"""Run matched EXAFS model/window/weight comparisons with the real first-shell driver."""

import argparse
import copy
import csv
import itertools
from collections import defaultdict
from pathlib import Path

import fit_pipeline as pipeline
from xafs_state import locked, read_json, save_json, signature


def make_cases(config, spec, base):
    selected = next((x for x in config["samples"] if x["id"] == spec["sample"]), None)
    if selected is None:
        raise ValueError("Unknown study sample")
    models = spec["models"]
    windows = spec["windows"]
    weights = spec["kweights"]
    if not models or not windows or not weights:
        raise ValueError("Specify reviewed models, windows and k-weight sets")
    if len({m["id"] for m in models}) != len(models):
        raise ValueError("Model labels must be unique")
    cases = []
    descriptors = {}
    for i, (model, window, kw) in enumerate(
        itertools.product(models, windows, weights), 1
    ):
        if set(model["set"]) - {
            "feff",
            "paths",
            "sigma_groups",
            "amplitude_groups",
            "model_review",
        }:
            raise ValueError(
                "Only structural model properties may vary between candidate models"
            )
        if set(window) - {"kmin", "kmax", "rmin", "rmax"}:
            raise ValueError("Only k/R window bounds belong in windows")
        record = {
            **copy.deepcopy(selected),
            **model["set"],
            **window,
            "kweights": pipeline.fit_weights(kw),
            "id": f"case_{i}",
        }
        bounds = {
            k: record.get(k, v)
            for k, v in dict(kmin=3, kmax=12, rmin=1, rmax=2.5).items()
        }
        if (
            not 0 <= bounds["kmin"] < bounds["kmax"]
            or not 0 <= bounds["rmin"] < bounds["rmax"]
        ):
            raise ValueError("Invalid comparison window")
        cases.append(record)
        descriptors[record["id"]] = {
            "model": model["id"],
            "window": bounds,
            "fit_kweights": record["kweights"],
        }
    batch = {**config, "samples": cases, "wavelet": False}
    return pipeline.validate(batch, base), descriptors


def read_parameters(folder):
    with (folder / "fit_parameters.tsv").open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def sensitivity_ranges(records):
    """Group only identical FEFF paths with the other study factors held fixed."""
    groups = defaultdict(list)
    for row in records:
        if row["status"] != "review_required":
            continue
        window = tuple(sorted(row["window"].items()))
        weights = tuple(row["fit_kweights"])
        for param in row["parameters"]:
            path = (
                row["feff_sha256"],
                param["path_index"],
                param["scatterer"],
                param["cn_status"],
            )
            for metric in ("cn_fit", "r_fit_A", "sigma2_A2"):
                if param.get(metric, "") == "":
                    continue
                value = float(param[metric])
                groups[
                    ("standard_s02", path, metric, (row["model"], window, weights))
                ].append((row["s02_probe"], value))
                if row["s02_probe"] == "central":
                    groups[
                        ("window_and_weights", path, metric, (row["model"],))
                    ].append(((window, weights), value))
                    groups[("model", path, metric, (window, weights))].append(
                        (row["model"], value)
                    )
    out = []
    for (factor, path, metric, held), result in groups.items():
        if len(set(str(x[0]) for x in result)) < 2:
            continue
        values = [v for _, v in result]
        out.append(
            dict(
                factor=factor,
                feff_sha256=path[0],
                path_index=path[1],
                scatterer=path[2],
                cn_status=path[3],
                metric=metric,
                held_fixed=held,
                compared=result,
                minimum=min(values),
                maximum=max(values),
                spread=max(values) - min(values),
            )
        )
    return out


def study(config_path, spec, output, resume=False, root=None):
    output = Path(output).resolve()
    config, labels = make_cases(
        read_json(config_path), spec, Path(config_path).resolve().parent
    )
    output.mkdir(parents=True, exist_ok=resume)
    with locked(output):
        central = output / "central"
        try:
            result = pipeline.execute(
                config,
                central,
                root,
                resume and (central / "checkpoints.json").is_file(),
            )
        except RuntimeError:
            result = read_json(central / "pipeline_result.json")
            if "standard" not in result:
                raise
        std = result["standard"]
        center = std["s02"]
        std_error = std["s02_error"]
        systematics = output / "sensitivity.json"
        previous = read_json(systematics) if systematics.exists() else {}
        engine = pipeline.engine_key(root)
        records = []
        for item in config["samples"]:
            name = item["id"]
            shifts = [("central", center)]
            if spec.get("vary_standard_s02", True) and std_error > 0:
                shifts.extend(
                    [
                        ("minus_1sd", center - std_error),
                        ("plus_1sd", center + std_error),
                    ]
                )
            for label, s02 in shifts:
                row = dict(
                    labels[name],
                    case=name,
                    s02_probe=label,
                    s02=s02,
                    standard_s02_error=std_error,
                    feff_sha256=item["input_sha256"]["feff"],
                )
                try:
                    if s02 <= 0 or s02 > 1.5:
                        raise ValueError(
                            "S0² perturbation outside the supported amplitude range"
                        )
                    if label == "central":
                        if name in result["errors"]:
                            raise ValueError(result["errors"][name])
                        folder = Path(result["directories"][name])
                        stats = read_json(folder / "fit_result.json")
                    else:
                        key = signature(
                            [engine, item, s02, config["standard"]["input_sha256"]]
                        )
                        prior = previous.get(key, {})
                        folder = output / prior.get("directory", ".")
                        if (
                            "fit.dpj" not in prior.get("files", {})
                            or pipeline.stage_files(folder) != prior["files"]
                        ):
                            folder = pipeline.fresh_stage(output, f"{name}_{label}")
                            stats = pipeline.fit_one(item, folder, "sample", s02, root)
                            previous[key] = {
                                "directory": str(folder.relative_to(output)),
                                "files": pipeline.stage_files(folder),
                            }
                            save_json(systematics, previous)
                        else:
                            stats = read_json(folder / "fit_result.json")
                    row.update(
                        status="review_required",
                        directory=str(folder.relative_to(output)),
                        r_factor=stats["r_factor"],
                        nind=stats["nind"],
                        nvar=stats["nvar"],
                        parameters=read_parameters(folder),
                        correlations=read_json(folder / "audit.json").get(
                            "correlations", []
                        ),
                    )
                except (ValueError, OSError, RuntimeError) as exc:
                    row.update(status="failed", error=str(exc))
                records.append(row)
                save_json(
                    output / "study_progress.json",
                    {"completed": len(records), "cases": records},
                )
        summary = {
            "sample": spec["sample"],
            "settings": spec,
            "cases": records,
            "sensitivity_ranges": sensitivity_ranges(records),
            "status": "partial"
            if any(r["status"] == "failed" for r in records)
            else "review_required",
            "comparison": "Compare models within a common window and weight set. Formal errors condition on fixed S0². Compare paired S0² probes separately from window and model dependence.",
        }
        save_json(output / "comparison.json", summary)
        with (output / "comparison.tsv").open(
            "w", encoding="utf-8", newline=""
        ) as stream:
            cols = [
                "model",
                "window",
                "fit_kweights",
                "s02_probe",
                "s02",
                "status",
                "r_factor",
                "nind",
                "nvar",
                "directory",
                "error",
                "path",
                "cn_status",
                "cn_fit",
                "cn_error",
                "r_fit_A",
                "delr_error_A",
                "sigma2_A2",
                "sigma2_error_A2",
            ]
            writer = csv.DictWriter(
                stream, fieldnames=cols, delimiter="\t", extrasaction="ignore"
            )
            writer.writeheader()
            for row in records:
                for param in row.get("parameters", [{}]):
                    writer.writerow(
                        {**row, **{k: param[k] for k in cols if k in param}}
                    )
        return summary


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("config", type=Path)
    p.add_argument("--spec", required=True, type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--demeter-root")
    a = p.parse_args()
    answer = study(a.config, read_json(a.spec), a.output, a.resume, a.demeter_root)
    print(answer["status"], a.output / "comparison.tsv")
    raise SystemExit(3 if answer["status"] == "partial" else 0)

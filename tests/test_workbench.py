import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import cif_tools
import feff_identity
import fit_pipeline
import fit_compare
import project_export
import review_view
import sample_plan
import scan_review
from xafs_state import file_hash, read_json, save_json
from xanes_reference import compare


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.raw = self.root / "raw"
        self.raw.mkdir()
        self.session_dir = self.root / "review"
        self.session_dir.mkdir()

    def test_feff_edge_and_absorber_cards(self):
        model = cif_tools.construct(
            {
                "cell": [3, 3, 3, 90, 90, 90],
                "sites": [{"id": "0", "element": "Fe", "frac": [0, 0, 0]}],
            }
        )
        cif = self.root / "fixture.cif"
        cif_tools.write_cif(model, cif)
        inp = self.root / "geometry.inp"
        cif_tools.feff_input(cif, "0", 4, inp, "L₃")
        self.assertEqual(feff_identity.read_identity(inp)["edge"], "L3")
        data = self.root / "data.chi"
        data.write_text("1 1\n2 1\n3 1\n")
        row = dict(
            absorber="Fe",
            edge="K",
            data=str(data),
            feff=str(inp),
            paths=[0],
            sigma_groups=["first"],
            calibration_record="test fixture",
            model_review="test fixture",
        )
        cfg = dict(
            standard=dict(row, id="ref", known_cn=6), samples=[dict(row, id="sample")]
        )
        with self.assertRaisesRegex(ValueError, "edge=K"):
            fit_pipeline.validate(copy.deepcopy(cfg), self.root)
        for record in [cfg["standard"], *cfg["samples"]]:
            record.update(absorber="Ni", edge="L3")
        with self.assertRaisesRegex(ValueError, "absorber=Ni"):
            fit_pipeline.validate(copy.deepcopy(cfg), self.root)
        for record in [cfg["standard"], *cfg["samples"]]:
            record.update(absorber="Fe")
        cfg["kweights"] = "2"
        self.assertEqual(
            fit_pipeline.validate(cfg, self.root)["samples"][0]["kweights"], [2]
        )
        with self.assertRaises(ValueError):
            fit_pipeline.fit_weights("1,1")

    def test_calibration_aliases_and_default_output(self):
        source = self.raw / "foil.txt"
        source.write_text("".join(f"{x} {x * x}\n" for x in range(9)))
        before = file_hash(source)
        cmd = [
            sys.executable,
            str(SCRIPTS / "xafs.py"),
            "calibrate",
            str(source),
            "--reference-energy",
            "5",
            "--window",
            "1",
            "7",
            "--observed-energy",
            "4",
        ]
        for args in (["--output", str(source)], ["--candidates", str(source)]):
            self.assertNotEqual(
                subprocess.run(cmd + args, capture_output=True).returncode, 0
            )
            self.assertEqual(file_hash(source), before)
        subprocess.run(cmd, capture_output=True, check=True)
        corrected = self.raw / "foil_calibrated.txt"
        self.assertTrue(corrected.exists())
        self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)

    def scans(self):
        grid = np.arange(0, 101, dtype=float)
        a = 1 / (1 + np.exp(-(grid - 42) / 2))
        b = 1 / (1 + np.exp(-(grid - 53) / 3))
        for name, y in [("a", a), ("b", b), ("mix", 0.35 * a + 0.65 * b)]:
            with (self.raw / (name + ".xdi")).open("w") as stream:
                stream.write(
                    "# sample: repeats\n# role: sample\n# state: stable\n# absorber: Fe\n# edge: K\n# energy unit: eV\n# Energy mu reference\n"
                )
                np.savetxt(stream, np.column_stack([grid, y, a]))
        s = scan_review.inventory(self.raw, self.session_dir)
        scan_review.commit_session(s, self.session_dir, [])
        return s, {r["path"].split(".")[0]: r["id"] for r in s["rows"]}

    def test_persistent_corrections_qc_and_selective_invalidation(self):
        session, ids = self.scans()
        self.assertFalse(any(r["issue"] for r in session["rows"]))
        report = scan_review.assess(session, "repeats", reference_window=[35, 49])
        self.assertTrue(all(s["relative_shift_eV"] == 0 for s in report["scans"]))
        merged = scan_review.merge(session, self.session_dir, "repeats", True)
        data = np.genfromtxt(
            self.session_dir / merged["file"], delimiter=",", names=True
        )
        self.assertTrue(np.all(data["n"] == 3))
        self.assertGreater(np.max(data["mu_sd"]), 0)
        changes = scan_review.edit(
            session,
            {"revision": 1, "edits": [{"id": ids["a"], "set": {"group": "separate"}}]},
        )
        scan_review.commit_session(session, self.session_dir, changes)
        self.assertFalse(session["products"]["repeats"]["current"])
        with self.assertRaisesRegex(ValueError, "revision"):
            scan_review.edit(session, {"revision": 1, "edits": []})
        self.assertTrue((self.session_dir / "review.html").is_file())
        scan_review.merge(session, self.session_dir, "repeats", True)
        self.assertTrue((self.session_dir / merged["file"]).is_file())
        row = session["rows"][0]
        with (self.raw / row["path"]).open("a") as f:
            f.write("102 0 0\n")
        with self.assertRaisesRegex(ValueError, "changed on disk"):
            scan_review.load_signals(session, row)

    def test_measured_reference_mixture_and_window_sensitivity(self):
        session, ids = self.scans()
        spec = {
            "target": ids["mix"],
            "references": [ids["a"], ids["b"]],
            "calibration_basis": "common fixture axis",
            "normalization": "already_normalized",
            "lcf": True,
            "fit_windows_eV": [[25, 80], [30, 82]],
        }
        report = compare(session, spec, self.root / "comparison")
        self.assertEqual(len(report["fits"]), 2)
        self.assertAlmostEqual(report["fits"][0]["weights"][ids["a"]], 0.35, places=6)
        self.assertTrue((self.root / "comparison" / "mixture_2.csv").exists())

    def test_plan_inverse_forward_and_uniform_layer_area(self):
        cfg = {
            "absorber": "Fe",
            "edge": "K",
            "sample": {"Fe2O3": 0.2, "C": 0.8},
            "diluent": "BN",
            "energies_eV": [7080, 7170],
            "powder_area_cm2": 0.5,
            "masses_mg": {"sample": 8, "diluent": 10},
            "windows": [{"material": "C", "beam_areal_g_cm2": 0.001}],
        }
        forward = sample_plan.plan(cfg)
        cfg.pop("masses_mg")
        cfg.update(
            target_step=forward["predicted_finite_energy_step"],
            target_post_tau=forward["total_tau_post"],
        )
        inverse = sample_plan.plan(cfg)
        self.assertAlmostEqual(inverse["sample_mg"], 8, places=6)
        self.assertAlmostEqual(inverse["diluent_mg"], 10, places=6)
        cfg["powder_area_cm2"] = 1
        self.assertAlmostEqual(sample_plan.plan(cfg)["sample_mg"], 16, places=6)

    def test_snapshot_execution_and_immutable_window_config(self):
        project = self.root / "history.fpj"
        with zipfile.ZipFile(project, "w") as z:
            z.writestr("order", "--- order\n---\n15: old\n16: new\ncurrent: 16\n")
            z.writestr("fits/old/fit.yaml", "fitted: '1'\nfit_performed: 1\n")
            z.writestr("fits/new/fit.yaml", "fitted: '0'\nfit_performed: 0\n")
        self.assertEqual(
            [s["number"] for s in project_export.snapshots(project) if s["executed"]],
            [15],
        )
        config = self.root / "config.json"
        save_json(
            config, {"standard": {"id": "s"}, "samples": [{"id": "r", "kmax": 12}]}
        )
        p = {
            "sample": "r",
            "config_hash": file_hash(config),
            "windows": {"kmin": 2, "kmax": 10, "rmin": 1, "rmax": 3},
        }
        out = self.root / "new.json"
        review_view.apply_window(config, p, out)
        self.assertEqual(read_json(out)["samples"][0]["kmax"], 10)
        self.assertEqual(read_json(config)["samples"][0]["kmax"], 12)
        p["config_hash"] = "stale"
        with self.assertRaisesRegex(ValueError, "changed"):
            review_view.apply_window(config, p, self.root / "other.json")

    def test_combined_uncertainty_grouping(self):
        records = []
        for model, r in [("a", 2.0), ("b", 2.1)]:
            for probe, offset in [("central", 0), ("plus_1sd", 0.01)]:
                records.append(
                    dict(
                        status="review_required",
                        window={"kmin": 3},
                        fit_kweights=[2],
                        model=model,
                        s02_probe=probe,
                        feff_sha256="one",
                        parameters=[
                            dict(
                                path_index="0",
                                scatterer="X",
                                cn_status="fixed",
                                cn_fit="",
                                r_fit_A=r + offset,
                            )
                        ],
                    )
                )
        ranges = fit_compare.sensitivity_ranges(records)
        self.assertAlmostEqual(
            next(x for x in ranges if x["factor"] == "model")["spread"], 0.1
        )
        self.assertTrue(all(s["metric"] != "cn_fit" for s in ranges))

    def test_partial_batch_retries_only_failed_or_changed_dependencies(self):
        config = {"standard": {"id": "std"}, "samples": [{"id": "one"}, {"id": "two"}]}
        destination = self.root / "batch"
        calls = []
        fail = {"one"}

        def engine(item, folder, mode, s02=None, root=None):
            calls.append(item["id"])
            folder.mkdir(parents=True)
            if item["id"] in fail:
                raise ValueError("fixture error for one independent sample")
            result = {"s02": 0.85, "s02_error": 0.02}
            save_json(folder / "fit_result.json", result)
            for n in [
                "fit.dpj",
                "fit_parameters.tsv",
                "fit_statistics.tsv",
                "reload_proof.json",
                "audit.json",
                "fit.log",
                "FIT_WORKFLOW.txt",
                "chi_k.dat",
            ]:
                (folder / n).write_text("simulation fixture")
            for w in (1, 2, 3):
                for n in [
                    f"fit_k{w}.dat",
                    *[f"fit_r{w}_{c}.dat" for c in ("mag", "re", "im")],
                ]:
                    (folder / n).write_text("simulation fixture")
            return result

        with patch.object(fit_pipeline, "fit_one", side_effect=engine):
            with self.assertRaisesRegex(RuntimeError, "Some samples failed"):
                fit_pipeline.execute(config, destination)
            self.assertEqual(calls, ["std", "one", "two"])
            fail.clear()
            calls.clear()
            resumed = fit_pipeline.execute(config, destination, resume=True)
            self.assertEqual(calls, ["one"])
            self.assertEqual(resumed["stages"]["two"], "reused")
            calls.clear()
            config["samples"][1]["kmax"] = 10
            fit_pipeline.execute(config, destination, resume=True)
            self.assertEqual(calls, ["two"])
            calls.clear()
            config["standard"]["kmax"] = 11
            fresh = fit_pipeline.execute(config, destination, resume=True)
            self.assertEqual(calls, ["std", "one", "two"])
            calls.clear()
            (Path(fresh["directories"]["one"]) / "fit.dpj").write_text(
                "changed fixture"
            )
            fit_pipeline.execute(config, destination, resume=True)
            self.assertEqual(calls, ["one"])

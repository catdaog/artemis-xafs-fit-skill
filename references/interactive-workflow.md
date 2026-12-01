# Interactive XAFS work

Use the installed Python with NumPy for scan review and SciPy for constrained reference mixtures. All workspaces and HTML previews are local. The viewer runs offline. Use explicit column mappings and measured calibration records where metadata is incomplete.

## Inventory, evidence and corrections

Run from the skill folder:

    python scripts/scan_review.py inspect SCAN_FOLDER --session NEW_SESSION
    python scripts/scan_review.py show --session SESSION
    python scripts/scan_review.py refresh --session SESSION

The JSON summary lists stable file IDs, roles, group suggestions, mapped 1-based columns and evidence, with uncertain rows first. `review.html` displays individual scans and reference channels. Open the relevant preview for the user. The display may subsample long spectra; all QC and numerical exports use full resolution. For screenshots or unsupported binary beamline files, ask for the underlying numerical export when a calculation requires it.

Interpret conversational updates against current file IDs. Group, role, acquisition state, batch, absorber, edge, units, energy shift, included status and column mappings are editable. A patch has the current integer `revision` and an `edits` list of `{"id":"<inventory ID>","set":{"group":"<reviewed group>","role":"sample"}}`. An update to `columns` replaces the complete channel map, using 1-based indices and names `energy`, `mu`, `i0`, `it`, `if`, `iref`, `reference`, `k`, `chi`. A fit-export k weighting is only removed if declared through `input_kweight`. Sample roles describe separate files; a simultaneous reference is a distinct channel within a scan.

    python scripts/scan_review.py edit --session SESSION --patch EDITS.json
    python scripts/scan_review.py merge --session SESSION --group GROUP --reference-window E_LOW E_HIGH

An HTML grouping change downloads the same edit JSON. Apply it in chat and regenerate the view. `--aligned` records reviewed prior alignment instead of deriving a shift. Group only comparable acquisition states. A relative shift comes from the selected common feature in the simultaneous references; absolute calibration has its own evidence. The merged CSV reports mean, between-scan sample SD and scan count on shared measured support. Revisions preserve earlier exports, and changed membership marks the corresponding product stale. The notes and issue messages belong with the visual evidence. High-energy roughness in μ(E) and high-k roughness in measured χ(k) have distinct meanings. Human review determines the usable range and whether to exclude an anomalous scan.

Before deciding to merge, run `review assess` with the same alignment arguments. It reports the relative reference shifts, RMS differences from the group mean, candidate spikes, and repeat-noise estimates in measured k bins for χ(k). Show these alongside the individual curves. The instrument's sampling grid and the selected reference-feature interval limit drift precision. A scan with an unusual signal remains included until the user or documented review changes its selection.

## Common entry point

Use `python scripts/xafs.py ROUTE --help`, or `.\scripts\run_xafs.ps1 ROUTE --help` on Windows. Use a Python environment with the relevant dependencies. The launcher also finds dependencies installed in `.deps/python`. These commands show the exact arguments for each route.

| Request | Command after `xafs.py` | Result |
|---|---|---|
| Check scans or adjust grouping | `review inspect / show / assess / edit / merge / refresh` | Offline preview, revisioned decisions, numerical merge |
| Compare measured references | `review compare --session SESSION --spec SPEC.json --output NEW_DIR` | Common-grid overlay, optional metrics and constrained mixtures |
| Plan a sample | `plan PLAN.json --output NEW_FILE.json` | Sample and diluent masses, estimated step, optical depth and transmission |
| Run or resume a batch | `fit CONFIG.json --output DIR [--resume]` | Real engine results, per-sample status and checkpoint record |
| Compare candidate EXAFS models | `study CONFIG.json --spec SPEC.json --output DIR [--resume]` | Matched fits, conditional errors, sensitivity ranges and logs |
| Inspect an old fit | `export PROJECT --list` then `export PROJECT --space k --weights 2 --output NEW_DIR` | Snapshot, dataset, original fit and export weights, data/fit/residual |
| Inspect a fit and propose new bounds | `view fit CONFIG.json --sample ID --folder FIT_DIR --output NEW.html` | Toggle curves, change line width or drag a k/R window |

For an old project use the requested executed snapshot. If the user asks for the latest, select the last executed record in project order. Report its number. For a multidataset project specify `--dataset` using its 1-based index. A saved snapshot's review status needs separate evidence. Exports read the project through Demeter.

The fit-view download includes the config hash and the old/new window is visible in the preview. Apply it with `view apply-window CONFIG.json --patch fit-window.json --output REVISED.json`, then `fit REVISED.json --output EXISTING_BATCH --resume`. A changed sample invalidates that sample and downstream analyses. Changing the standard invalidates all fits calibrated against it. Old engine directories and exports remain accessible. Show process stage during long operations and the exact failed input or stage on recovery. In the final response lead with the scientific answer and uncertainty, then give the actual usable files, review status and verification basis.

## Preparation inputs

Install `requirements-preparation.txt` for the xraylib attenuation tables. Supply `sample` and `diluent` as chemical formulas or mappings of formulas to mass fractions summing to one. Supply `absorber`, `edge`, `energies_eV` as two energies bracketing the edge, `powder_area_cm2` for the uniform weighed layer, and optionally `angle_from_normal_deg`. Use `target_step` and `target_post_tau` to solve for two masses in transmission mode. Supply `masses_mg` with `sample` and `diluent` for a forward calculation. Windows take `material` and `beam_areal_g_cm2` along the incident beam. `mode: fluorescence` estimates incident attenuation at the proposed masses; detector response and emitted-photon escape require their own model. The predicted step is a finite-energy difference, sensitive to other edges and background within those energies. Record the inputs and coefficients. See the [CatMass paper](https://journals.iucr.org/s/issues/2023/05/00/rv5174/) and the [xraylib API](https://github.com/tschoonj/xraylib/wiki/The-xraylib-API-list-of-all-functions).

## Reference spectra and EXAFS comparisons

For measured XANES set `target` to an inventory ID and `references` to distinct IDs. Supply `calibration_basis` and either `normalization: "already_normalized"` or `normalization` with `pre_eV` and `post_eV` windows plus a top-level `e0_eV`. Optional `edge_window_eV` and `white_line_window_eV` specify the actual features to measure. Enable `lcf` with `fit_windows_eV` as a list of intervals; optional `reference_sets` enumerates physically plausible subsets to test. Fits use nonnegative weights summing to one. Results include residuals and alternative-window/reference solutions. Explain the reference-set dependence of weights. [Larch XANES methods](https://xraypy.github.io/xraylarch/xafs_xanes.html)

For an EXAFS study, use a validated batch config plus a study spec with `sample`, `models`, `windows` and `kweights`. Each model has an `id` and `set` containing reviewed FEFF/path/group overrides. Windows are objects containing k/R bounds; weight sets are lists of integers. Every model is run at every supplied window/weight setting on the same sample spectrum. FEFF paths must be reviewed for the selected R range. `vary_standard_s02` defaults to true and refits at the measured standard amplitude ± one standard error. `comparison.tsv` contains path-level conditional errors; `comparison.json` separates matched window/weight effects, S₀² sensitivity and comparable path/model spreads. Inspect residuals at the recorded directories. New paths or different FEFF structures require a scientific correspondence before comparing path values across models. Failed conditions remain in the report. A sensitivity range is distinct from a confidence interval.

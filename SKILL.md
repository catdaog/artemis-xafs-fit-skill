---
name: artemis-xafs-fit-skill
description: Review synchrotron XAFS scans and correct grouping, plan sample masses, compare experimental XANES references, fit EXAFS with Artemis/FEFF, run Morlet wavelets or FDMNES, and export completed project curves for Origin. Use for 同步辐射看谱、分组、配样、拟合、谱图导出 and model sensitivity.
---

# Artemis XAFS Fit Skill

Build a reproducible chain from raw/reference data to checked EXAFS or XANES results. Preserve source data and projects. Keep structure provenance, calibration choices, actual engine inputs/outputs, numerical exports, and the model decision record.

## Route the task

On Windows, use `scripts/run_xafs.ps1 ROUTE` to select the real Python and installed analysis dependencies. On other systems use `python scripts/xafs.py ROUTE`. The standalone scripts remain available.

- Follow the stated intent immediately. For a bare beamtime folder, inventory it first with `scripts/scan_review.py inspect FOLDER --session NEW_WORKSPACE`. Read [references/interactive-workflow.md](references/interactive-workflow.md) for scan QC, group corrections, previews, merging, and fit-window updates.
- For a short chat response, show the answer or current decision first, uncertain file assignments next, and the relevant plots/files. Offer the supporting metrics and full parameters on demand. Use the user's language. A clear request to export, compare, run a wavelet, or fit proceeds directly. If the goal is ambiguous, recommend a supported action and explain why. Reuse established display preferences; verify scientific settings from the current acquisition.
- Translate a plain-language correction into an edit of the current revision. Show the before/after assignment, evidence and affected products. Rerun only the affected steps within the user's request. Ask one focused question only if a missing decision changes the scientific interpretation. For a merge decision, show the overlay, reference drift and flagged scans together.
- Plan a transmission pellet or estimate absorption at a specified fluorescence geometry using `scripts/sample_plan.py`. Compare measured XANES references through the scan review's `compare` route. Export previously executed FPJ/DPJ results with `scripts/project_export.py`. Run a matched EXAFS robustness study with `scripts/fit_compare.py`. See the [interaction and commands guide](references/interactive-workflow.md).

- **EXAFS wavelet / 小波变换 / Morlet / Origin k–R matrix:** read [references/wavelet.md](references/wavelet.md). Use `scripts/exafs_wavelet.py` or the Windows launcher `scripts/run_wavelet.ps1`. A standalone transform needs numerical χ(k) and its preprocessing/column definitions; it does not require an S0² calibration, FEFF calculation, fit, or DPJ. For a fit plus WT, execute and validate both branches and deliver their packages separately. This route is for EXAFS, not μ(E) or XANES.
- **XANES / 近边:** for experimental reference overlays and LCF, use `xafs.py review compare`. For structural simulations or refinement, read [references/xanes-fdmnes.md](references/xanes-fdmnes.md) and use `scripts/run_xanes.ps1` or the FDMNES helpers. Apply the relevant branch's intake and completion contract.
- **Combined XANES + EXAFS:** execute and label each branch separately; use EXAFS as independent structural constraints and compare the combined evidence. Do not apply one branch's output verifier to the other.
- **EXAFS:** follow the existing routes and invariants below.

The remaining routes in this section apply to EXAFS.

- For CIF search, explicit structure construction, K/L-edge CIF-to-FEFF export, or a resumable standard-to-samples pipeline, read [references/structure-and-pipeline.md](references/structure-and-pipeline.md). Use `cif_tools.py` and `fit_pipeline.py` and record model review status.

- Before fitting, read [references/intake-and-fit-questionnaire.md](references/intake-and-fit-questionnaire.md) and confirm only the missing high-impact items. For unanswered noncritical items, apply and record its conservative defaults.
- For the complete foil → S0² → sample workflow, read [references/workflow.md](references/workflow.md).
- For absorber-edge choice, elemental-standard structures, coordination, and k-weight selection across elements, read [references/element-guidance.md](references/element-guidance.md).
- Before interpreting or reporting a fit, read [references/basic-principles.md](references/basic-principles.md) for the EXAFS equation, parameter correlations, Fourier-transform meaning, independent-point limit, and calibration-versus-`Delta E0` distinction.
- Before setting bounds, accepting parameters, or comparing models, read [references/parameter-constraints.md](references/parameter-constraints.md).
- For Athena/Artemis/FEFF downloads or transmission-sample mass, absorber loading, dilution, and edge-step calculations, read [references/software-and-sample-preparation.md](references/software-and-sample-preparation.md).
- Before returning results, read [references/deliverables.md](references/deliverables.md) and build the required file package. Numerical files are mandatory when a fit was run.
- Before downloading spectra or CIFs, read [references/sources.md](references/sources.md). Verify live URLs and licensing; record URL, retrieval time, hash, phase, and citation.
- When calling Demeter programmatically or repairing/rerunning an FPJ/DPJ, read [references/demeter-api.md](references/demeter-api.md).

## EXAFS scientific invariants

0. First confirm the experimental purpose, absorber/edge, sample/reference mapping, calibration basis, structural model, and which parameters are fixed or fitted. Do not repeat information already present in the files or conversation, and do not ask the user to supply a numerical `S0²`; derive it from the same-edge standard.
1. Calibrate the simultaneous foil or accepted standard using the documented convention for the current beamline, absorber and edge. Inspect `dμ/dE`, identify the specified feature, and record its observed and assigned energies with the calibration shift.
2. Propagate one measured energy shift only to spectra collected under the same beamline/monochromator calibration. Do not copy a shift across unrelated runs merely because the element is the same.
3. Determine `S0²` using a standard measured at the same absorber edge, with known coordination and a physically defensible FEFF model. Fix the standard's crystallographic degeneracy while fitting `S0²`, `ΔE0`, `ΔR`, and `σ²` with a low-parameter model. Do not transfer `S0²` between unrelated absorber elements or edges without validation.
4. Fix the derived `S0²` for sample fitting unless the user explicitly requests a sensitivity analysis. Distinguish theoretical FEFF degeneracy, fitted effective CN, and fixed values.
5. Download an experimental CIF for the correct phase and verify formula, polymorph, space group, cell, occupancies, disorder, temperature, and source. A convenient structure is not automatically the right structure.
6. Add all materially contributing paths for the chosen R range. Start with the complete first shell, then extend to metal-metal, farther ligand, and multiple-scattering paths only when the window requires them. Select k weighting primarily from the dominant backscatterer, not automatically from the absorber. The historical Teo-Lee heuristic is `k³` for `Zscatterer < 36`, `k²` for `36 < Zscatterer < 57`, and `k¹` for `Zscatterer > 57`; mixed shells and modern quantitative fits should normally be checked with simultaneous k weights 1, 2, and 3.
7. Prefer the smallest identifiable parameterization. Reject negative `σ²`, unreasonable `|ΔR|`, extreme `ΔE0`, boundary hits, `Nvar >= Nind`, correlations above 0.95, or an inconsistent path/`ipot` mapping even if the R-factor is low.
8. Report distances as `R = Reff + ΔR`, not `Reff` alone. Report k/R windows, weights, windows, fixed parameters, path degeneracies, uncertainties, correlations, `Nind`, `Nvar`, reduced χ², and R-factor.
9. For transmission samples, calculate absorber mass from composition, edge, illuminated area, and target edge step. Do not reuse a fixed sample:BN ratio across materials. Treat total catalyst mass, absorber mass fraction, diluent mass, total optical thickness, and edge step as different quantities. A practical starting target is an edge step near 1, total optical thickness around 2–3, and edge step below about 1.5; verify with the beamline and measurement geometry.
10. Do not return plots or prose alone after fitting. The default delivery is exactly one validated DPJ, k1/k2/k3 data-fit tables, R1/R2/R3 data-fit tables, one TSV parameter table, and one `FIT_WORKFLOW.txt`. Here R1/R2/R3 mean Fourier transforms at k weights 1/2/3; each file includes magnitude, real, and imaginary components. Reopen the DPJ in Artemis or load it with the matching Demeter project loader and record the actual check. Keep raw scans, logs, structures, audits, and hashes in the working directory; add them to an `audit` delivery only when requested.
11. Never label simulated, reconstructed, example, or unexecuted output as fitted data. If Demeter/FEFF cannot run or required inputs are absent, return a missing-input or blocked-run record instead of fabricating numerical fit files.
12. To support a specific path, compare fits without and with that path and check residuals, parameter stability, correlations, and chemical plausibility. A peak label, wavelet maximum, or lower R-factor alone does not prove atom identity; describe long-range paths such as La···C as scattering correlations unless bonding is independently established.

## Reusable helpers

- `scripts/exafs_wavelet.py`: complex Morlet EXAFS WT with κ=10/σ=1 defaults, explicit k weighting and scale-to-R mapping, shared-grid batch/residual analysis, Origin matrices, and numerical readback verification. See the wavelet reference for the exact formula; `cmor10-1` is not its parameter equivalent.
- `scripts/run_wavelet.ps1`: Windows launcher for numerical WT generation and verification using a real Python executable.
- `scripts/fdmnes_runtime.py`: locate/install an explicitly selected official FDMNES distribution and run real, isolated calculations with timeout, executable/input/output hashes, logs, and failure checks.
- `scripts/xanes_cluster.py`: extract a symmetry-expanded, fully occupied Cartesian cluster from a checked CIF, with absorber/site mapping and provenance.
- `scripts/xanes_fit.py`: actual simulation, radius convergence checks, staged spectral alignment and bounded geometry refinement; each changed geometry is recalculated by FDMNES. Export native spectra, residuals, conditional uncertainties, multi-start/model comparisons, and a workflow record.
- `scripts/run_xanes.ps1`: Windows launcher for probe/install/simulate/converge/fit; skips the unusable WindowsApps Python alias.
- `scripts/fetch_reference.py`: download a direct XAS/CIF URL or COD CIF ID, validate the payload, and write a provenance sidecar.
- `scripts/foil_calibrate.py`: list derivative-peak candidates, then apply a user-reviewed calibration feature without changing row order or non-energy columns.
- `scripts/run_demeter.ps1`: probe a Windows Demeter bundle and run a Perl/Demeter script in an isolated short-path runtime.
- `scripts/demeter_first_shell_fit.pl`: standard mode fits S0² at known CN; sample mode fixes standard-derived S0² with fixed or fitted effective CN and configurable σ² groups.
- `scripts/cif_tools.py`: COD formula search, symmetry-expanded site inventory, explicit P1 candidates, supercells/substitution/vacancies and K/L-edge FEFF cluster export.
- `scripts/fit_pipeline.py`: standard-to-samples runner with input hashes, failure gates, standard-derived S0² and actual DPJ/export consistency checks.
- `scripts/check_project.py`: validate DPJ archive, actually reload via Demeter, and compare re-exported data and parameters. Free-text attestations cannot bypass this.
- `scripts/audit_fit_log.py`: machine-check common Artemis/Demeter failure modes.
- `scripts/suggest_xafs_settings.py`: report absorber/edge cautions, likely elemental-foil structure/CN, and Teo-Lee k-weight suggestions from the actual scatterers.
- `scripts/build_xafs_delivery.py`: by default validate and assemble the flat nine-file delivery; use `--profile audit` only when extended provenance files are requested.

Use the helpers as building blocks, not as permission to select a phase, derivative peak, or FEFF paths without scientific inspection. If automatic and visual checks disagree, pause before changing calibration or the structural model.

Log audit exit codes are 0=machine checks passed, 2=failed, 3=incomplete/unparseable. None substitutes for scientific acceptance. Parameter schema v3 adds cn_status, cn_error and s02_error. Fixed crystallographic CN must leave cn_fit/cn_error blank; fitted CN requires its uncertainty. Final packaging requires fit_status=accepted after review and a real DPJ reload; FPJ inputs must first be saved as a fit DPJ.

## EXAFS completion contract

When a fit was actually run, completion requires the validated flat directory defined in [references/deliverables.md](references/deliverables.md): one `<final-fit>.dpj`, `k1_data_fit.csv` through `k3_data_fit.csv`, `R1_data_fit.csv` through `R3_data_fit.csv`, one `fit_parameters.tsv`, and one `FIT_WORKFLOW.txt`. Do not include duplicate parameter formats or extra folders by default.

`FIT_WORKFLOW.txt` must record inputs, calibration/preprocessing basis, structure/path model, fixed and fitted parameters, k/R windows, fit weights, constraints, model decision, export steps, DPJ integrity check, and source-file modification status. Reopen/load the project, run `scripts/build_xafs_delivery.py` in its default minimal profile, then run `verify`. Preserve all source and audit files outside the default package. If the DPJ is absent or cannot be opened, do not call the delivery complete. A fit is not complete merely because an Artemis plot or low R-factor exists.

## Wavelet completion contract

For a requested WT, deliver the verified numerical package defined in [references/wavelet.md](references/wavelet.md): raw amplitude matrices with rows R/columns k, separately labelled shared-normalized matrices, complex coefficients, axis/algorithm/input records, and Origin import instructions. Run the WT verifier and report what actually ran. Record the Morlet formula, κ/σ, scale-to-R mapping, k weight, input weighting, common measured support, taper, boundary influence and normalization. R is apparent and uncorrected for scattering phase. A WT maximum alone does not identify an element, determine CN, or increase the number of independent EXAFS observations.

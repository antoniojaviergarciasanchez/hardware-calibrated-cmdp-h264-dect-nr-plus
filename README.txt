SUPPLEMENTARY MATERIAL — FINAL MANUSCRIPT REVISION

Manuscript: A Hardware-Calibrated CMDP Framework for Embedded H.264 Video over DECT NR+
Prepared from the evidence accompanying Response_to_Reviewers_EN_v4.docx.

This package contains the distinct studies listed below. Numerical results are preserved from
their archived sources. No new drone measurements, controller-training results,
or resource benchmarks were generated while preparing this manuscript revision.

01_original_432/reproducibility
  Original hardware aggregates, historical model trajectories and figures,
  executable reference model, 432-action catalog, one-/two-/three-step planning,
  six one-factor fixed controls, search-width check, tests and documentation.
02_M4_resources
  Original Apple M4 time/RSS measurements (18 fresh-process runs) and separate
  OS-attributed CPU-energy estimates (six runs), instrumentation and raw records.
03_fixed_action_validation
  Final a1/a2 measured aggregates, unchanged-a0 predictions and per-metric errors.
04_individual_calibration
  Separate a1/a2 fits and an a0 identification control, their parameters,
  predictions, residuals and window trajectories. No joint fit is used here.
05_calibration_horizons
  Exact 434-action catalog, three fixed calibrations, 18 expanded simulations,
  six original-catalog controls, all decisions/paths/window results, clock checks
  and independent result-verification code.
07_adaptive_baselines_table4
  R2.3 and final Table 4: historical RO/FA and additional RB/FR/QF at -10%,
  0%, and +10% load. Includes model code, inputs, full-precision results,
  verification records, and 15-row table exports with explicit provenance.
  Start with 07_adaptive_baselines_table4/README.md. Historical FA is retained;
  the separate FA_replay experiment is not substituted into the manuscript table.
provenance_archives
  Original source ZIP packages, copied byte for byte. These historical archives
  retain their original names and may include dated Spanish editorial material.
  The English working guides and scientific files above define this delivery.

QUICK VERIFICATION
From this directory, using Python 3.10 or newer:
  python3 verify_evidence.py
The command reads the packaged evidence without changing it.

For the final adaptive-control table (read-only):
  python3 07_adaptive_baselines_table4/export_table4.py --check
The package README gives the separate-output simulation reproduction command.

For the original numerical tests:
  cd 01_original_432/reproducibility
  python3 -m pip install -e .
  python3 -m unittest discover -s tests -v
The numerical core uses the standard library; plots require matplotlib/numpy.
The dependency ranges are in the original requirements.txt and pyproject.toml.

To reproduce the independent calibrations:
  python3 04_individual_calibration/reproduce_individual_calibrations.py
Outputs go to 04_individual_calibration/generated/. The archived results remain
unchanged. The model equations and response assumptions are unchanged.

To verify or rerun the horizon study, first copy 05_calibration_horizons to a
separate working directory so that archived outputs remain intact. In that copy:
  python3 run_integration.py --verify
  python3 verify_results.py
  python3 run_integration.py --fit a0_control --catalog 432
  python3 run_integration.py --fit a0_control --catalog 434
  python3 run_integration.py --fit a1_only --catalog 434
  python3 run_integration.py --fit a2_only --catalog 434
  python3 verify_results.py
Each --fit command covers both scenes and H=1/2/3. Logged wall times are not a
resource benchmark. Calibration remains fixed during every planning run.

M4 resource replication is optional and platform-specific. Follow the English
02_M4_resources/README.txt. Its energy counter requires the documented macOS
interface. These observations belong to the original 432-action study and must
not be assigned to the 434-action extension or to drone execution.

EVIDENCE SCOPE
The additional measured aggregates are the final values supplied by the authors;
raw source/decoded video pairs and original event-level hardware logs are not
redistributed. Original a0 latency is one pooled 481.4-ms observation. Prediction
with unchanged a0 calibration, individual fitting, cross-configuration transfer,
and adaptive simulations are distinct assessments. PSNR differences are reported
in dB; percentages over dB values in historical exports are arithmetic diagnostics.
The historical 2.8% residual is not a uniform guarantee for all model configurations
or adaptive sequences. Per-metric cross-configuration outputs are preserved.

SOURCE_PROVENANCE.json records source locations/hashes. PACKAGING_CHANGES.json
identifies the portable entry point, row filtering and documentation changes.
SHA256SUMS.json covers the final delivered files. Paths in provenance records are
historical identifiers; the scientific entry points use local relative paths.

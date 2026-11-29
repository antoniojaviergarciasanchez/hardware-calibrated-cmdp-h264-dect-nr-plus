# Hardware-Calibrated CMDP for Embedded H.264 over DECT NR+

This revision copy supports **“A Hardware-Calibrated CMDP Framework for Embedded H.264 Video over DECT NR+.”** The original release recalculates statistics and figures from archived aggregate and model-output CSVs. It does not independently regenerate every trajectory or selected action from raw hardware records. The 20 October 2026 revision adds a reproducibility audit, exact horizon-search counts, and a generic horizon-search solver. See `docs/revision_reproducibility.md` for the inputs still needed to run matched video-performance comparisons.

```bash
python scripts/audit_revision.py
python -m unittest discover -s tests -v
```

This local revision has not been published as a new GitHub release. This folder retains the original study and its historical documentation. Matched H=1/2/3 model results are included under results/reviewer2_comparisons. The final a1/a2 measurements, individual recalibrations and 434-action integration are supplied in the separately labeled folders of the complete final supplement. Target-device execution remains unmeasured.

## New executable reference experiment added 21 October 2026

The package now also provides a fully specified **new** action-conditioned
reference model, numerical reward weights, range/Hamming action-change
normalization, and aggregate-identifiable parameter combinations. It generates
new trajectories from scratch rather than reading historical model-output CSVs:

```bash
python scripts/run_documented_reference.py --plots
```

Read `docs/documented_reference_v2.md` before interpreting these results.
`configs/documented_reference_v2.json` separates design assumptions from the
available hardware aggregates. Generated results go to
`results/documented_reference_v2/`. These additions do not recover the original
historical weights, identify unobserved IDR/P size variance, or reproduce the old
2.8% residual as a prediction guarantee. Existing paper files and archived
results are unchanged.

## What is included

- The fixed physical, interface, queue, and action-space configuration used in the paper.
- Aggregate measurements from the 60-s static and 180-s dynamic drone experiments.
- The calibrated model outputs used to calculate the normalized residuals and the reported maximum absolute residual of 2.8% after rounding.
- The 13-epoch model-derived trajectories used in Figures 4 and 5.
- The five-component deterministic schedule and its fixed-action comparison used in Figure 6.
- Ordinary-least-squares code for the QARC-inspired rate-only sensitivity analysis.
- The matched-workload calculation and figures comparing the published original QARC architecture with the CMDP controller.
- Unit and regression tests for the equations and every headline numerical result.

## Evidence boundaries

The package keeps three kinds of evidence separate:

1. **Hardware measurements.** `data/hardware/aggregate_measurements.csv` contains real scenario-level measurements from the experimental platform.
2. **Model-derived values.** The epoch trajectories and deterministic-schedule results under `data/model/` are outputs of the calibrated trace-driven model, not raw hardware telemetry.
3. **Literature-reported QARC quantities.** The original-QARC comparison uses the architecture and training times reported by Huang *et al.* It does not claim to retrain or execute the original neural policy on the DECT NR+ traces.

The action-restricted **QARC-inspired** surrogate is a separate comparison. It is fitted in the common calibrated environment using bitrate as the sole explanatory/control dimension, while the full-action schedule coordinates bitrate, frame rate, GOP/IDR period, aggregation, and recovery mode.

Event-level hardware logs and embedded firmware are not redistributed. The available research export contains the aggregate measurements and model-derived trajectories used in the manuscript. The event-level schema and single-pass estimators are included so authorized traces can be processed without changing the implementation. No synthetic event log is presented as measured evidence.

## Quick start

Python 3.10 or newer is required.

```bash
git clone https://github.com/antoniojaviergarciasanchez/hardware-calibrated-cmdp-h264-dect-nr-plus.git
cd hardware-calibrated-cmdp-h264-dect-nr-plus
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
python scripts/reproduce_all.py
python -m unittest discover -s tests -v
```

Equivalent Make targets are available:

```bash
make setup
make reproduce PYTHON=.venv/bin/python
make test PYTHON=.venv/bin/python
```

## Reproduce individual analyses

```bash
python scripts/calibrate_model.py
python scripts/generate_figures_4_5.py
python scripts/generate_figure_6.py
python scripts/compare_qarc_inspired.py
python scripts/compare_original_qarc.py
```

Generated PDFs and PNGs are written to `results/figures/`; numerical tables and machine-readable summaries are written to `results/tables/` and `results/metrics/`.

## Original QARC source

The original QARC implementation is maintained by its authors at <https://github.com/thu-media/QARC> under the BSD 3-Clause license. To inspect the exact upstream revision used as the documentary reference:

```bash
python scripts/fetch_original_qarc.py
```

The script checks out commit `02c081703e5fd8fd0787b308aed3a48283d1ad7f` into the ignored directory `external/QARC/`. QARC requires its legacy Python 2.7/TensorFlow 1.15 environment. It is not vendored into this repository, and the paper’s original-QARC comparison is an architecture/input/training-time comparison rather than a processor-normalized runtime benchmark.

## Repository map

```text
configs/                 Fixed paper configuration
data/hardware/           Measured hardware aggregates
data/model/              Calibrated model and schedule trajectories
data/literature/         Published QARC assumptions
src/dect_cmdp/           Equations, calibration, schedule, and comparisons
scripts/                 One-command reproduction entry points
tests/                   Unit and numerical-regression tests
results/                 Generated figures, tables, and metrics
docs/                    Optional event-level hardware-trace schema
```

## Expected headline values

- Maximum absolute normalized calibration residual: `2.8399%`, reported as `2.8%`.
- Action catalog: `4 x 3 x 3 x 4 x 3 = 432` candidates.
- Dynamic trace: `13 x 432 = 5,616` candidate evaluations.
- QARC-inspired rate-only latency slope: `1.348 ms/(kbit/s)`.
- Full-action latency slope: `0.515 ms/(kbit/s)`.
- Reduction in local latency sensitivity: `61.8%`.
- Original-QARC visual inputs versus CMDP state inputs: `2,246,400` versus `117`, or `19,200:1` by count.

## Citation

```bibtex
@software{garcia_sanchez_2026_dect_cmdp_code,
  author  = {Antonio-Javier Garcia-Sanchez and Joan Garcia-Haro and
             Rafael Asorey Cacheda and Laura Garcia Garcia and
             Maria Dolores Perez Guirao},
  title   = {Reproducibility Package for A Hardware-Calibrated CMDP
             Framework for Embedded H.264 Video over DECT NR+},
  year    = {2026},
  version = {1.0.0},
  url     = {https://github.com/antoniojaviergarciasanchez/hardware-calibrated-cmdp-h264-dect-nr-plus}
}
```

## License

The code in this repository is released under the MIT License. The original QARC repository remains governed by its own BSD 3-Clause license.

# Reviewer 2 numerical comparisons

The supplement includes matched model-only horizon and fixed-action studies.
See `docs/reviewer2_experiments.md` for the complete protocol and evidence scope.

```bash
python scripts/run_documented_reference.py
python scripts/run_reviewer2_comparisons.py
python scripts/run_reviewer2_comparisons.py --width 4 --output-dir results/reviewer2_comparisons_width4
python scripts/export_reviewer2_artifacts.py
```

H=2/3 use beam-limited planning, not exhaustive optimization. All figures are
model predictions; local Apple M4 execution times are not drone measurements.
Off-action hardware prediction errors cannot be calculated from these runs.


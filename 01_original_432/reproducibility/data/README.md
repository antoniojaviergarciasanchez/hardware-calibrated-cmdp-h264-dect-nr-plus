# Data provenance

This directory deliberately separates evidence by provenance.

- `hardware/aggregate_measurements.csv` contains scenario-level measurements obtained from the physical drone platform and reported in the paper. These are real hardware aggregates.
- `model/calibration_outputs.csv` contains scenario-level outputs of the calibrated model used for the residual calculation.
- `model/fixed_point_trajectories.csv` contains the 13 model-derived epochs plotted in Figures 4 and 5. They are not raw time-resolved hardware measurements.
- `model/schedule_trace.csv` contains the model-derived fixed-action and deterministic full-action trajectories plotted in Figure 6. The action columns record the complete five-component schedule used by the reproducibility scripts.
- `literature/original_qarc_assumptions.csv` contains quantities reported for the original QARC architecture and matched-workload quantities defined in this study.

The event-level encoder, H264D, H4DX, UART, and decoded-frame logs are not redistributed because the available research export contains only the aggregate measurements and model-derived traces used in the manuscript. The calibration module also supports event-level CSV schemas documented in `docs/raw_trace_schema.md`; placing authorized raw traces in a separate directory enables the single-pass estimators without changing the source code.


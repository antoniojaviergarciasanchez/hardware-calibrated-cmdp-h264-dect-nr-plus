# Matched planning horizon and fixed action experiments

These computations answer the numerical parts of Reviewer 2's questions using
the executable specification in Section IV-F. They are model predictions, not
additional drone recordings or independent off-action hardware validation.
The quality response outside the measured action is the declared proxy.

## Reproduce the computations

From the reproducibility-package root, with its requirements installed:

```bash
python -m unittest discover -s tests
python scripts/run_documented_reference.py
python scripts/run_reviewer2_comparisons.py
python scripts/run_reviewer2_comparisons.py --width 4 --output-dir results/reviewer2_comparisons_width4
python scripts/export_reviewer2_artifacts.py
```

The first model run resolves the common latency offset. The comparison reads
that resolved configuration and the hardware aggregate table, never stored
selected-action trajectories. The figure exporter writes to
`results/reviewer2_comparisons/artifacts` by default. Its optional
`--manuscript-dir PATH` selects a LaTeX project directory. Raw CSV/JSON outputs
are independent of that destination.

## Matched protocol

- Static duration 60 s, dynamic duration 180 s; twelve 5-s/15-s windows each.
- Same 432 actions, 0.95 discount, rewards, initial state, interface/radio
  configuration, latency/queue/decodability thresholds, and fixed random seeds.
- Horizons 1, 2, 3 use the same calibrated-parameter persistence forecast. No
  future event samples or realized execution-loss outcomes enter prediction.
- Only the first planned action is executed; the horizon is truncated at the
  recording boundary. Reward ties use the deterministic queue/age/change/order
  convention. Empty feasible sets trigger a reported, unverified fallback.
- Width-eight beam search expands the full catalog from each retained prefix,
  then retains the eight highest-scoring feasible prefixes. H=1 is the exact
  immediate-reward maximizer; H=2/3 are approximate, not exhaustive optima.
- The main horizon experiment gives all planners a common 7344-candidate
  per-decision budget. The algorithmic CPU fraction uses that common budget,
  not measured processor time. This deliberately enlarged experimental budget
  permits the comparison: only H=1 fits the original 432-candidate budget.
- Without feasibility pruning the width-eight per-decision maxima are 432,
  3888, 7344. Boundary truncation yields 5184, 43200, 77760 per scenario when
  eight feasible prefixes are retained at each applicable depth.
- Width four is a prespecified search-width sensitivity check, not a tuned
  alternative selected to maximize reported performance.

## Fixed references

The fixed comparison uses a0=(200,10,3,10,IDR gated), plus R=150, R=250, F=8,
G=6, A=6, and drop-old, changing one component at a time. All policies start
from the same empty-queue state and initial previous action a0. Changed fixed
actions incur their initial switching cost. They are not filtered out when
infeasible; their violations are reported rather than hidden.

## Outputs and interpretation

- `summary.csv`: image-weighted latency and quality proxy, decoded rate,
  reconstructed-video bitrate, queue peaks, window-mean latency violations,
  reward, candidate counts, fallback count, and pending image count.
- `trajectories.csv`: every executed window, selected action, state-derived
  outputs, explicit drops, and feasibility status.
- `decisions.csv`: horizon depth, candidate count, score, and local wall time.
- `protocol_and_manifest.json`: machine/Python details, source/input hashes,
  forecast rule, common budget, and evidence scope.
- `beam_width_sensitivity.json`: action-sequence and metric differences between
  widths four and eight, produced after both experiments.

Timing uses one sequential Python execution on the recorded workstation.
Median/p95/max summarize the twelve decisions, not independent timing trials.
They cannot be presented as ESP32/nRF9151 decision times or energy savings.
Window-mean latency violations are not inter-image interruption counts.
Final in-flight images are recorded separately and are not fabricated losses.
The measured 2.8% archived calibration residual is not recomputed from these
comparisons and does not validate unmeasured actions. The no-loss closure also
cannot establish comparative robustness of recovery modes under radio losses.

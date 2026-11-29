# OJCOMS-07363-2026 revision audit, 20 October 2026

Update, 21 October 2026: a newly specified executable reference model is now
available in `reference_dynamics.py` and `reference_reward.py`, with its own
configuration and generated outputs. Read `documented_reference_v2.md` for the
full numerical specification and provenance. It does not recover the historical
controller implementation described as missing in the original audit below.

## Run

```sh
python -m pip install -e .
python scripts/audit_revision.py
python -m unittest discover -s tests -v
```

`results/revision/` contains the full 432-action catalog, seven representative
fixed actions, an SHA-256 data manifest, exact shared-prefix search-tree counts,
the eight recalculated aggregate residuals, and a machine-readable evidence audit.

The additional fixed actions are a protocol, not hardware runs or new video
simulations. No test error for them is reported. The horizon figure counts
transitions; it does not show runtime, energy, or video quality.

## What the original archive actually reproduces

The original scripts replot stored model-output CSVs and recalculate their
aggregate statistics. `calibration.py` computes residuals between two stored
aggregate tables; it does not estimate a full action-conditioned dynamics model.
`schedule.py` provides a feasible-action selection function but its paper-result
entry point reads the archived action trajectory instead of rerunning that
function. The underlying transition callback, numeric reward weights, smoothed
encoder moments, per-window service/reliability estimates, and raw traces were
not found in the available archive. This revision preserves the archived numbers
and makes that distinction explicit. It does not invent missing coefficients.

## Planning solver

`src/dect_cmdp/planning.py` implements exact deterministic receding-horizon search
for H = 1, 2, or 3 (and other horizons). It requires a pure transition function,
reward, feasibility predicate, causal forecasts, and numeric discount factor from
the experiment configuration. Infeasible prefixes are pruned. Complete ties use
the caller-specified deterministic key, then stable catalog order. Empty feasible
sets are returned explicitly. The function applies no invented safe fallback.

Its unit tests use explicitly synthetic, two-action mathematical examples. Those
tests establish solver correctness only; their performance is not attributed to
the drone, DECT NR+, or the manuscript's video experiments.

## Completing the requested performance comparison

Recover the archived transition implementation and reward configuration first.
Use identical action catalogs, weights, thresholds, initial states, and causal
forecast rules for all horizons. At each decision apply only the first selected
action, advance through a common exogenous recording, and replan. Count all
candidate transitions and record median, p95, and maximum decision time on a
named processor and software environment. Use a common frozen forecast if future
service is unknown; any oracle look-ahead must be a separately labeled upper
reference. Report latency, occupancy, decodability/recovery, quality, violation
counts, and decision costs. Do not use the 2.8% in-sample residual as uncertainty
for unmeasured actions.

For independent hardware validation, collect new runs of `aRminus`, `aRplus`,
`aF`, `aG`, `aA`, and `aD` without refitting the original calibration. Match scene,
duration, radio settings, clock alignment, PSNR reference, and startup handling.
Run each as a fixed comparator as well. Report all errors, including failures.
Do not convert model predictions into hardware measurements or claim that a
protocol has already been executed.

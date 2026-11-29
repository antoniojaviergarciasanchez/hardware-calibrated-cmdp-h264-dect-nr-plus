# Executable reference model and numerical specification

21 October 2026

## Scope

This implementation makes a **new reference experiment** executable. It does not
recover the numerical settings used to generate the historical paper results.
New outputs go only to `results/documented_reference_v2/`; historical results,
paper figures, the manuscript, and Overleaf are unchanged.

The program reads `data/hardware/aggregate_measurements.csv` and the fixed paper
configuration. It never reads historical `fixed_point_trajectories.csv`,
`calibration_outputs.csv`, or `schedule_trace.csv`. It generates image jobs,
propagates each action through FIFO queues and decoder recovery, computes the
reward, and selects a feasible action. No new hardware observations, trained RL
policy, independent prediction validation, or matched QARC execution are claimed.

## Execution

From the package root, with Python 3.10 or newer:

```sh
python -m pip install -e .
python scripts/run_documented_reference.py --plots
python -m unittest discover -s tests -v
```

The numerical code uses only the Python standard library; plotting additionally
uses matplotlib. Without installation, run the script directly and use
`PYTHONPATH=src python -m unittest discover -s tests -v` for tests. For a quick
baseline-only run, append `--skip-schedule`. For an isolated second run, append
`--output-dir /path/to/another/directory`. Numeric outputs must agree for fixed
inputs. The manifest records the input and source SHA-256 hashes. Local elapsed
time messages describe the executing computer, not the drone processor.

## Numerically identifiable aggregate combinations

| Parameter | Static | Dynamic | Meaning |
| --- | ---: | ---: | --- |
| Delivered-to-nominal image-rate fraction | 0.82 | 0.81 | F_hw/10, a combined pipeline-availability factor |
| Mean encoded bytes per decoded image | 2522.865854 | 4035.493827 | 1000 B_hw/(8 F_hw) |
| Reference PSNR-Y in dB | 38.5 | 32.5 | Aggregate quality anchor at a0 |
| Recording duration in seconds | 60 | 180 | Existing scenario duration |

These quantities inherit rounding of the existing hardware aggregates. The
availability fraction is **not** an H4DX delivery ratio, and the all-image mean
does not identify separate IDR/P means or variances. Quality anchors match the
input by definition and do not establish a rate-quality response curve.

There is one pooled latency target, 481.4 ms. Conditional on the stated service
and image-size closure, one shared nonnegative observation offset is fitted as
`b = max(0, 481.4 - (L_static_network + L_dynamic_network)/2)` in ms. This is a
closed-form moment match, equivalently a scalar least-squares fit of the pooled
mean. Equal scenario weights are assumed because the original counts of latency
observations per scenario are unavailable. The offset does not identify separate
capture, encoder, scheduling, or decoder delays. Its resolved value is exported.
The old 2.8% residual is not a prediction-error bound for this new model.

## Explicit unmeasured assumptions

| Closure parameter | Default | Status |
| --- | ---: | --- |
| Offered complete-H4DX service | 450000 bit/s | Assumed, not inferred saturation capacity |
| H4DX unit delivery ratio | 1.0 | No-loss reference assumption |
| IDR-to-P size ratio | 3.0 | Assumed split of the all-image mean |
| Within-class size coefficient of variation | 0.0 | Deterministic closure, not measured zero variance |
| Frame-rate size exponent | 0.5 | Unmeasured encoder response |
| Quality gain per doubling of per-image size | 6 dB | Unmeasured rate-quality proxy slope |
| Freshness limit | 500 ms | Design threshold |
| Required SPS/PPS available | true | Recovery initialization assumption |

All values are specified in `configs/documented_reference_v2.json` and exported
with their provenance. Zero observed long interruptions does not imply rho = 1.
Two runs at one fixed action cannot uniquely identify these closure parameters.
The existing estimators can calculate IDR/P moments, unit delivery ratio, and
per-window achieved H4DX goodput if genuine event-level records are supplied.
Synthetic records must not be labeled as hardware measurements.

## Action-conditioned transition

`src/dect_cmdp/reference_dynamics.py` supports all 432 action tuples. Full state
includes the three job queues, coding and clock phases, image/reference IDs, and
decoder synchronization. This augments the nine scalar telemetry summaries;
those summaries alone would not make this event-level model Markovian.

1. A 10-Hz capture clock is thinned to the selected F and then by the identified
   availability factor. Assuming this factor remains fixed for other actions
   is an explicit extrapolation assumption.
2. The reference P-image size is `mean_bytes/(1+(IDR_ratio-1)/G0)`. An IDR has
   `IDR_ratio` times that size. Both sizes are multiplied by
   `(R/R0)*(F0/F)^beta` under a new action. G sets IDR frequency. Changing G
   starts a new IDR on the next generated image, without altering queued jobs.
3. An image needs `ceil(X/54)` records and `ceil(records/A)` H4DX units. Complete
   padded units contain `8+64*A` bytes. Aggregation does not cross image jobs.
4. SPI serializes `64*records` bytes at 8 MHz. Each radio unit consumes
   `max(8*(8+64*A)/C_offered,0.0021)` seconds, respecting request pacing. The
   carrier, MCS, and power field remain the fixed recorded radio configuration.
   This is not a waveform model or an identified MCS/power response surface.
5. An image with N units is complete with probability `rho**N`, assuming
   independent homogeneous outcomes. Counter-based draws are repeatable.
   Planning and execution seeds differ, so candidate prediction does not read
   future realized execution losses. Incomplete images are discarded.
6. UART serializes raw complete H.264 bytes at 921600 baud and ten bits/byte.
   Unrecorded additional UART framing is explicitly omitted. The shared offset
   is added to observation latency and age, not to a particular physical queue.
7. `retain` preserves complete jobs even when their references are missing; the
   decoder identifies invalid predictive output. `drop_old` additionally drops
   stale predictive jobs at stage boundaries, without preempting an in-progress
   transfer. `idr_gated` suppresses data lacking a valid reference chain until
   a complete IDR with its required SPS/PPS restores synchronization.
8. Capacity is checked before whole-image admission. Overflow, incomplete jobs,
   stale drops, and recovery-gate drops are explicit loss categories. Pending
   work retains its original size, aggregation, and references after a change.
   No clipping makes excess work disappear.

The realization uses complete-image jobs. Multiple slices, partial-NAL error
concealment, competing users, HARQ, and correlated loss bursts are not modeled.
The quality proxy is `Q0 + 6*log2(size_scale)` by default, not PSNR calculated
from newly encoded and decoded pixel arrays.

## Numerical reward

The new dimensionless rule is

`r = Q/40 - 0.2*L/500 - 0.2*age/500 - 2*(1-y) - 0.05*change`.

Q is mean decoded-image quality proxy in dB, L is mean decoded-image latency in
ms, and age is the greater of pending-job age and latest decoded-image age at
window end, including the observation offset. y is the fraction decoded among
images classified in the window: decoded, irrecoverably dropped, or forwarded
but undecodable. Pending work is not classified as delivered or lost. Without
decoded output, Q is zero and latency uses the age proxy. With no classified
images, y is zero.

The weights `(1,0.2,0.2,2,0.05)` are newly prespecified preferences, not fitted or
recovered historical weights. In the paper's unnormalized units the equivalent
weights are `(0.025 per dB,0.0004 per ms,0.0004 per ms,2,0.05)`. Q is scaled,
not clipped; 40 dB is not a measured upper bound. No optimality is claimed. The
explicit discount factor 0.95 is available for future horizon extensions and
does not affect an H = 1 argmax.

## Action-change normalization

`change = (abs(R-R_prev)/150 + abs(F-F_prev)/4 + abs(G-G_prev)/7
           + abs(A-A_prev)/6 + I[D != D_prev])/5`.

The implementation reads each numeric range from the action catalog. Hamming
distance is used for the unordered recovery modes. The distance is symmetric,
zero for identical actions, and bounded by 1. Initial comparisons use a0.
For a change from a0 to `(250,8,6,8,drop_old)`, the distance is 0.519047619 and
the weighted penalty is 0.025952381.

## Selection and computational scope

One-step feasibility requires mean latency at most 500 ms, peak queue occupancy
at most 0.75 of capacity, at least one decoded image, no invalid forwarded image,
and y = 1 within numerical tolerance. This is strict: losses can make the set
empty. The recovery fallback is then explicitly logged and not called safe.

The CPU field is only an algorithmic enumeration-budget proxy: a full search
consumes 432 of 432 permitted candidates. It is not a measured CPU-time, memory,
or energy normalization. A physical computational-cost constraint still requires
instrumentation on the target processor.

Reward ties prefer lower peak pressure, lower age, smaller action change, and
stable catalog order. Candidate scores and reward terms are exported. This
audit-oriented implementation retains candidate records and copies queued state;
it does not claim constant total memory or optimized embedded execution.

Each scenario has 12 transition windows and 13 endpoints: `12*432 = 5184`
candidate evaluations, not an extra full transition at the initial endpoint.
These new counts differ from the historical 13-decision count. The existing
`planning.py` solver can accept these dynamics, but H = 2/3 video-performance
experiments have not been executed in this addition.

## Outputs

- `identified_aggregate_parameters.json`: identifiable combinations and offset.
- `parameter_provenance.csv`: values, sources, and identification/assumption status.
- `resolved_design.json`: weights, scales, closure parameters, and seeds.
- `all_candidate_scores.csv`: every action's reward terms and feasibility.
- `new_reference_trajectories.csv`: newly generated actions and metrics.
- `new_baseline_vs_aggregate.csv`: baseline diagnostic, not independent validation.
- `new_reference_summary.csv`: new-model aggregates.
- `run_manifest.json`: source/input hashes and evidence boundaries.
- `new_reference_static/dynamic.pdf` and `.png`: optional new-model plots.

Tests cover all 432 transitions, purity, repeatability, split-run equivalence,
image conservation, all three queue overflow categories, retained queued-job
settings, complete-IDR recovery, parameter-set requirements, normalized changes,
reward monotonicity, and empty feasible sets. Existing historical regression
tests are preserved. New outputs need review before any manuscript replacement.

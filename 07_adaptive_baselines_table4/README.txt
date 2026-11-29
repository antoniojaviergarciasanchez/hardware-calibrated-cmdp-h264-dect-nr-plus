MATCHED RE-EVALUATION OF THE ARCHIVED TABLE-4 FA ACTION SEQUENCE
Date: 2026-11-29

This package contains two DIFFERENT analyses, identified explicitly:

1. historical_table4_reproduced.csv reproduces the original Table 4 exactly
   from the 13 stored observations in inputs/schedule_trace.csv and the
   original ordinary-least-squares sensitivity code. It does not regenerate
   the original action-conditioned outcomes. The available historical code
   fits archived outcome values; it is not an executable transition model
   for new controller actions.

2. summary.csv, trajectories.csv and candidate_scores.csv provide a NEW
   matched simulation with the supplied action-dependent reference model.
   The exact first twelve archived FA actions are replayed alongside RB, FR
   and QF. It is not the original Table-4 simulator, not a replacement of FA
   by H=1, and not a hardware experiment. There is no claim that these values
   equal the historical FA results.

RUN
  python3 run_matched_replay.py
Optional separate repeat output:
  python3 run_matched_replay.py --output results_repeat

Only Python's standard library and the copied reference source are needed.
The code verifies checksums of the packaged input files. It additionally
verifies original source files if a private original-source manifest is
present. That optional manifest is excluded from the portable ZIP.

COMMON NEW PROTOCOL
Dynamic scene, 180 s, twelve 15-s windows. Each uses the archived source demand
and FA action at its left boundary (0,15,...,165 s). The 180-s row is a terminal
observation, not a thirteenth executed action. All controllers start with empty
queues and previous action a0. Calibration, availability, latency offset,
radio/service assumptions, rewards and action catalog remain unchanged.

Additional declared modeling assumption: in window i, the calibrated mean
encoded-frame size is multiplied by (1+delta)*B_i/261.5, for delta=-0.1,0,+0.1.
B_i is the archived source-demand value and 261.5 kbit/s is the measured a0
dynamic reconstructed bitrate. This maps external source load to new frame
sizes. It is not a new measured relation. Already queued frames retain their
original sizes and aggregation. All states and fractional generation credits
carry over between windows. The quality law and reference quality are left
unchanged; no source-complexity-to-quality law is inferred or invented.

The mean input demand across these twelve windows is 257.6666667 kbit/s
before scaling, versus 257.0 kbit/s across the original thirteen points.
Thus the new means are 231.9 / 257.6666667 / 283.4333333 kbit/s. Actual generated
and decoded rates also depend on the applied action and queue outcomes.

FA_replay uses the archived sequence unchanged at all perturbations. It is
an open-loop replay; the missing historical FA optimizer is not rerun.
Its decision-selection cost is recorded as unavailable, not zero.

RB reacts to the preceding window. FR checks four bitrate-only candidates
using the unchanged reward. QF checks 432 joint candidates and maximizes
predicted PSNR among feasible actions. Their exact original decision rules
are retained from the previous adaptive-baseline study. FR and QF use only
the current source-size factor, assuming persistence for the next window;
they receive no future source samples. Candidate count / 432 is only an
enumeration-budget proxy, not physical CPU use or elapsed time.

OUTPUT INTERPRETATION
For video-performance presentation use decoded-frame-weighted latency and
PSNR alongside delivered fps and no_decoding_windows. Delivered fps = total
decoded frames / 180 s. Feasible windows satisfy the model's latency, queue-peak
and decodability checks. These means and counts are not the original thirteen-
point Table-4 aggregation.

IMPORTANT NO-DECODING CONVENTION: The unchanged transition function substitutes
the end-window video-age indicator (already including the calibrated offset)
for latency, and zero for quality, when a
window decodes no frames. These are failure/control placeholders, not observed
image latency or PSNR. The raw equal-window means retained for audit include
these placeholders. The frame-weighted metrics give such windows zero weight;
the no_decoding_windows count must therefore accompany them. Additional
decoding_window_* means explicitly exclude these windows. The raw
window_latency_violations count includes age-substitute failures; the separate
decoding_window_latency_violations count includes only windows decoding frames.

At +10% the FA replay has one no-decoding window. Its raw equal-window latency
1914.8115 ms and quality 32.4893 dB include the failure placeholders; they must
not be described as mean latency/quality of decoded video. The decoded-frame-
weighted means are 552.7174 ms and 34.9350 dB, with an outage in one of 12 windows.
The source model processes whole-image jobs: in that window, the 16,568-byte
IDR exceeds the 16,384-byte UART queue capacity, compared with 15,062 bytes
for that IDR at nominal load. The archived action in this window specifies
300 kbit/s and 6 frames/s. The whole IDR job is dropped; subsequent dependent
frames are not decoded. This is a consequence of the declared atomic-frame
model, not a measured loss on the physical system.

Results must not be spliced into the original Table 4 as though the protocol
and FA outputs were unchanged. A revised common-model table must identify
the FA replay and these modeling conventions explicitly. No measured 2.8%
error bound or hardware validation follows from this new simulation.

VERIFICATION
- Exact reproduction of the historical Table-4 numeric outputs.
- All 144 new window image-conservation checks and 12 whole-run checks.
- Exact archived FA action sequence at each perturbation.
- Prediction/execution equality for selected FR/QF actions under the declared
  deterministic delivery assumptions.
- Six regression cases reproduce the previously archived RB/FR/QF actions
  and metrics with constant source load (both scenes).
- A second complete evaluation is checked for byte-identical numerical files.
- Original files and manuscript are not modified.

See results/protocol.json and results/verification.json for machine-readable
details, and results/differences_vs_fa_replay.csv for all direct differences.

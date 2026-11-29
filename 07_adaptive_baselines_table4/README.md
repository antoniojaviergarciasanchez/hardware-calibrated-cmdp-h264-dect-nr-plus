# Adaptive controls in manuscript Table 4

This package supports response R2.3 and the final manuscript comparison of **RO, FA, RB, FR, and QF** under **-10%, 0%, and +10%** encoded-load perturbations.

The 36 files extracted from `FA_RB_FR_QF_Matched_Reevaluation.zip` are preserved byte for byte, including the original [protocol guide](README.txt), code, inputs, full-precision outputs, and verification records. This landing guide and the table export utility make the final manuscript's selection of results explicit.

## Locate the manuscript results

- [Full-precision Table 4](manuscript_table4/table4_full_precision.csv): 15 rows, with source and aggregation columns.
- [One-decimal Table 4](manuscript_table4/table4_one_decimal.csv): the manuscript's displayed metrics, with the same provenance columns.
- [Historical RO/FA results](results/historical_table4_reproduced.csv): the original thirteen-instant sensitivity analysis.
- [Additional executable-model results](results/summary.csv): use the `RB`, `FR`, and `QF` rows for manuscript Table 4.

`FA_replay` in `results/summary.csv` is a separately documented replay using the executable model. It is **not** the historical FA series in the manuscript table and is excluded from both Table 4 exports.

The historical RO/FA analysis averages thirteen instants. The additional RB/FR/QF evaluation uses twelve 15-s windows, decoded-frame-weighted latency and PSNR-Y, and endpoint-averaged normalized queue pressure. Violation rates refer to instants or windows, respectively. The table supports the descriptive comparison documented in the manuscript; it does not turn these procedures into a single identical-protocol benchmark. FA queue pressure remains `NR`. A queue-pressure value displayed as `0.0` may be positive before rounding.

## Verify or reproduce

Run from this directory with Python 3.10 or newer. The entry points require only the standard library and the included reference modules.

```sh
# Read-only check of the published table exports against the archived results
python3 export_table4.py --check

# Regenerate the two display exports from archived results (no simulations)
python3 export_table4.py

# Rerun the original sensitivity calculation and additional model evaluations
# into a separate directory, preserving the archived results
python3 run_matched_replay.py --output /path/to/new/results

# Check that a rerun reproduces the table exports
python3 export_table4.py --results-dir /path/to/new/results --check
```

The replay also runs six constant-load regression controls. Archived verification records cover 144 window conservation checks, 12 run checks, prediction/execution checks, the original FA action sequence, and repeatability. See [verification.json](results/verification.json), [repeat_verification.json](repeat_verification.json), and [protocol.json](results/protocol.json).

The original private-source manifest is intentionally absent from this portable package. A portable rerun reports `originals_available=0`, whereas the archived author-machine verification records `23`. Consequently, provenance JSON files and their checksums can differ even when the numerical CSV outputs are identical. Packaged input/source hashes are checked independently through `local_input_sha256.json`.

All results retain their stated model-based scope. The new evaluations do not establish a hardware prediction-error bound. The final Table 4 exports use the archived numerical precision; only the separate display export rounds metrics to one decimal.

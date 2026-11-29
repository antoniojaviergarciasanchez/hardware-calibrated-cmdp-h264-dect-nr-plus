# ESP32-P4 standalone planner benchmark

This application executes the C transition model and H = 1, 2, and 3 planners on
an ESP32-P4. It is a standalone benchmark image: it does not configure a camera,
encode video, issue SPI transfers, or send commands to the nRF9151. Its video
outputs are model predictions. This package does not contain measured target
timings or memory results; those are generated only when the image runs on a
device.

The project uses the shared sources in `../../src` and public API in
`../../include`. The ESP-IDF API calls and Kconfig names were checked against the
locally available ESP-IDF 6.1 headers. Record the exact ESP-IDF version and
toolchain used for your build.

## Configure and build

From an ESP-IDF-enabled shell:

```sh
cd examples/esp_idf
idf.py set-target esp32p4
idf.py menuconfig
idf.py build
idf.py size
```

Before building for a particular board, select its actual chip revision, flash
configuration, PSRAM line mode and frequency, and CPU frequency in menuconfig.
No 32-MB PSRAM size or CPU clock is forced by this project's defaults. PSRAM
support and boot initialization are enabled, and the default allocator requires
PSRAM. The SDK's remaining defaults still need to be reviewed for the unit in
use. Select an appropriate PSRAM clock and verify initialization before
profiling; record it with the results.

The supplied silicon target (ESP32-P4 revisions 1.0–1.99) and 1000-Hz RTOS tick
match the archived standard firmware's build configuration. They still need to
match the physical unit used for this benchmark. With the currently checked
ESP-IDF defaults this target selects a 360-MHz CPU clock and 200-MHz PSRAM clock;
these are build settings, not measured operating frequencies of the drone.

Under **CMDP benchmark**:

- Fixed calibration: `0` = a0 (default), `1` = a1, `2` = a2.
- Catalog: 432 original actions (default), or 434 with a1 and a2 added.
- Model/planner allocation: PSRAM (default), or internal RAM for an explicit
  comparison. Allocation failure stops the benchmark; it does not silently
  switch memory regions or become an action fallback.
- Optional reference power: zero by default, which disables energy estimation.
  A positive integer value in mW must have a separately documented source,
  component scope, and operating conditions.
- Cooperative yield period: 50 ms by default. Allocation/release callbacks
  check this interval and yield one RTOS tick when due. Zero disables these
  callbacks' yields without disabling watchdogs.

The component is compiled with `-fno-fast-math -ffp-contract=off` to preserve the
floating-point operation ordering used in the reference calculations.

The main-task stack default is 16 KiB. Validate stack usage for the actual
compiler/build before embedding the controller in a production task. The
benchmark does not disable the task or interrupt watchdog. Its allocator
cooperatively yields one RTOS tick when the configured interval has elapsed,
allowing idle tasks to run during long synchronous planner calls. These checks
are driven by allocation/release callbacks: they do not impose a hard bound on
work performed between callbacks. The task also yields between decisions and
cases, outside timing. The core planner API remains synchronous. If execution
still exceeds a watchdog or a decision deadline, that is a failed deployment
check; profiling and incremental integration are needed before production.

Building does not flash the board. Deployment replaces the selected application
image, so use a dedicated test board or preserve the existing firmware and select
the intended serial port before deploying this standalone benchmark. No flash
or device operation is performed by any file in this project.

## Execution and CSV records

Each invocation runs 3 repetitions × 2 scenes × 3 horizons, with 12 decisions per
run: 18 runs and 216 decisions. Each run starts with empty model queues and a0
as the previous action. Static and dynamic windows last 5 and 15 simulated
seconds, respectively. The calibration stays fixed throughout the invocation.
H = 2/3 use width 8. All horizons receive the common H3 evaluation budget and
are truncated at the final window. Only the first selected action advances the
model.

`esp_timer_get_time()` brackets only `cmdp_plan()`. Model execution, logging,
sorting, heap snapshots, and between-decision yields occur outside that interval.
Allocator instrumentation and its cooperative yields remain inside the planner
and contribute to the reported duration. Durations are elapsed wall time and can include scheduling
and interrupt effects. The 3 repetitions share one boot and allocator state;
they are not independent power cycles or processes. No warm-up run is discarded.

Serial output contains tagged records with matching `*_HEADER` lines:

- `META`: SDK, target, configured CPU clock, selected memory region, calibration,
  catalog size, repetitions, beam width, reference power, and cooperative yield period.
- `DECISION`: zero-based step and action ID, fallback flag, status, elapsed time,
  evaluation count, allocation peaks, in-call cooperative yield count, and model video results.
- `SUMMARY`: per-run median, p95, maximum and total planner time, evaluation
  count, allocation data, planner/run cooperative yield counts, feasibility/fallback
  counts, and model video results. Run-level yields include state advance and
  cleanup; they exclude the unconditional between-decision/case yields.
- `HEAP`: separate internal-RAM and PSRAM totals, free bytes, boot-time
  low-watermark sums, and largest free block, before and after each run.
- `ERROR`: incomplete run or invalid configuration. Do not include such a run
  as a successful twelve-decision timing result.

The p95 uses inclusive linear interpolation at rank `0.95 × (n − 1)` in the
sorted twelve decision durations. The median uses the same rule at p = 0.5.
Video averages are weighted by decoded frames. An empty feasible set is the
only condition that selects the explicitly flagged fallback action; that action
is not thereby certified feasible. Memory failure and invalid input stop the
run. The benchmark checks that a completed planner call releases its temporary
allocations and that each complete run releases its model allocations.
Before counting a window as feasible, the outcome's normalized computational
cost is set to its planner evaluation count divided by the common evaluation
budget, matching the reference protocol.

Compare action IDs, evaluation counts, decoded-frame counts, reconstructed bit
rate, PSNR-Y estimates, and model latency against the host/reference results for
the same calibration and catalog before interpreting target timings.

## Meaning of the memory figures

The custom allocator prepends an aligned bookkeeping header and uses
`heap_caps_aligned_alloc()` with the selected capability mask. Returned payloads
are aligned to `max_align_t`; allocation headers and alignment padding are
excluded from the requested-byte counters.

`peak_requested_in_call_bytes` includes the persistent input state plus temporary
planner allocations. `additional_peak_above_input_state_bytes` subtracts the
outstanding requested bytes immediately before that call. `run_peak_requested_bytes`
also covers model execution between planner calls, including the brief overlap
between old and new model states. It is therefore a distinct scope from the
largest additional planner allocation.

These counters do not include static variables, catalog storage, task stacks,
code, logging, allocator metadata, SDK tasks, or camera/codec/radio buffers. They
are not total firmware RAM usage or an RSS measurement. Use the linker size/map
for static allocations and device instrumentation for full-system and stack
usage.

Internal RAM and PSRAM snapshots use disjoint capability masks. Their
`heap_caps_get_minimum_free_size()` results are sums of each region's low
watermark since boot; regions can reach those minima at different times. These
are not synchronized per-run memory peaks. Do not add those low-watermark-derived
numbers to the custom allocation peaks, since the same allocations contribute
to both observations.

## Optional conditional energy reference

Energy estimation is disabled by default: `CONFIG_CMDP_REFERENCE_POWER_MW=0`
produces `NaN` in the final summary field. The benchmark does not measure power
or energy. If a positive reference power is explicitly supplied, it calculates:

```text
conditional_reference_energy_J = sum_planner_ms × reference_power_mW / 1000000
```

`META` records the supplied power value. Document its source, component scope,
and operating conditions alongside the resulting CSV. This constant-power
scenario is not measured CPU or platform energy and is not a guaranteed maximum.
Its applicability depends on the chip revision, clock, workload, memory, and
peripheral configuration. Only an instrumented power trace can provide the
actual energy per decision. Keep this calculated column separate from measured
duration columns when reporting results.

Sources: [ESP-IDF heap APIs](https://docs.espressif.com/projects/esp-idf/en/stable/esp32p4/api-reference/system/mem_alloc.html),
[ESP timer](https://docs.espressif.com/projects/esp-idf/en/stable/esp32p4/api-reference/system/esp_timer.html).

## Aggregate captured measurements

Save complete serial output, including the `META`, header, `DECISION`, `SUMMARY`,
and `DONE` records. From the package root, use Python 3.9 or newer:

```sh
python3 tools/summarize_esp.py device_serial.log -o target_summary.csv
```

Multiple complete logs for different calibrations or catalogs can be supplied.
The helper rejects benchmark `ERROR` records, missing decisions or runs,
duplicate runs, incompatible metadata, and unsuccessful/incomplete sessions.
It requires three repetitions of twelve decisions for both scenes and each
horizon, and checks summary statistics against the decision records.

For each calibration/scene/horizon/catalog combination, the output reports the
median of the three run medians with their minimum–maximum range, the largest
run p95, the largest run maximum, and the maximum requested-allocation peaks
in MiB. Memory figures retain the allocator scopes described above and do not
become full firmware RAM measurements. If an explicit nonzero reference power
was configured, the optional conditional median decision energy is the median
of run medians multiplied by that reference power. Otherwise it remains `NaN`.
No example measurement log is included: supply logs captured from the device.

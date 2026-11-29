# ESP32-P4 simulation harness

This variant executes one UART-selected scene/horizon and twelve decisions per
virtual boot. See ../../README_ES.txt and ../../CPU_INSTRUMENTATION.md for build,
protocol, timing, CPU attribution and conditional-energy definitions.

Unlike the original v1 benchmark, this simulation variant does not execute three
repetitions per case. The main task is pinned to CPU0; runtime counters are 64-bit
and use the guest ESP timer. No physical board was flashed or measured.

# Simulated planner CPU accounting

The new benchmark runs one selected scene/horizon per emulator process, with
one repetition and twelve decisions. After `SIM_READY`, inject `0 1\n` for
static/H1, for example. Scene 1 is dynamic; horizons are 1, 2, or 3.
`SIM_DONE,<scene>,<horizon>,1_run_12_decisions` marks completion. Six independent
processes cover the two scenes and three horizons without changing the ELF.
The original ESP32_CMDP_C_v1 project is unchanged.

`DECISION` and `SUMMARY` retain planner-call elapsed time from
`esp_timer_get_time()`. State advancement and console output are outside that
interval. `SIM_CPU` additionally records both planner-only and wider
instrumented-window endpoints, absolute task counters, their difference, and
the task share of one core during the wider window. `SIM_CPU_SUMMARY` sums these
intervals and uses the ratio of sums for the percentage.

The wider window begins before `taskYIELD()` plus
`vTaskGetInfo(NULL, &status, pdFALSE, eRunning)`, and ends after repeating that
pair following the planner call. The forced yield causes the local ESP-IDF
FreeRTOS kernel to account for the running segment before reading its counter,
even when the same task is selected again. Reading `ulRunTimeCounter` without
this boundary can omit the current running segment. The task is pinned to CPU0;
scheduling and interrupts remain enabled. The existing callback-driven 50-ms
cooperative yield policy is retained.

Required configuration: `CONFIG_FREERTOS_GENERATE_RUN_TIME_STATS=y`,
`CONFIG_FREERTOS_USE_TRACE_FACILITY=y`,
`CONFIG_FREERTOS_RUN_TIME_STATS_USING_ESP_TIMER=y`, and
`CONFIG_FREERTOS_RUN_TIME_COUNTER_TYPE_U64=y`. Runtime counters therefore use
the guest ESP timer in microseconds. Compilation fails if these settings are
absent. The local RISC-V port implements its runtime clock with
`esp_timer_get_time()`; `vTaskSwitchContext()` accumulates the elapsed segment,
whereas `vTaskGetInfo()` simply copies that accumulated value.

Task CPU time includes boundary-accounting overhead and interrupt time while
the task is current. It excludes periods when the task is blocked or another
task is current. It is not instruction-exclusive CPU time or total dual-core
utilization. The wider elapsed window includes the measurement overhead; no
baseline subtraction or CPU-percentage clamping is applied.

All times are guest/emulator observations. They are not cycle-accurate ESP32-P4
hardware performance, drone measurements, or a validated energy measurement.
Any constant-power multiplication is a separately declared conditional energy
scenario. The existing optional reference-power setting defaults to zero.

Local implementation references inspected: ESP-IDF
`components/freertos/FreeRTOS-Kernel/tasks.c` (`vTaskSwitchContext`,
`vTaskGetInfo`), `portable/riscv/port.c` (`vPortYield`,
`xPortGetRunTimeCounterValue`), and `components/freertos/Kconfig`.

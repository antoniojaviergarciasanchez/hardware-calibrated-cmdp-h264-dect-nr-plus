# Conditional energy scenarios for the emulated planner

These calculations assign constant reference power to the planner's **guest elapsed interval**. They are not electrical measurements, isolated CPU energy, or validated predictions of consumption on the drone.

The primary source is Espressif's **ESP32-P4 Chip Revision v1.3 Datasheet, version 1.2**, Section 5.6, **Table 5-7, printed pages 81–82**. The following entries are typical active-mode chip currents at **360 MHz**. The two current columns distinguish peripheral clocks disabled or enabled; they are not minimum and maximum ratings. [Official current table and footnotes](https://documentation.espressif.com/esp32-p4-chip-revision-v1.3_datasheet_en.pdf#page=81).

| Scenario | Published workload | Peripheral clocks | Typical reference current | Assumed reference power at 3.3 V |
|---|---|---|---:|---:|
| CoreMark, clocks disabled | One core executes CoreMark; the other is idle | All disabled | 70 mA | 0.2310 W |
| **Main scenario: CoreMark, clocks enabled** | One core executes CoreMark; the other is idle | All enabled | 92 mA | **0.3036 W** |
| Dual-core memory access | Both cores execute 32-bit data accesses | All enabled | 123 mA | 0.4059 W |

The **3.3 V conversion is an explicit modeling assumption**. Table 5-2, page 79, specifies 3.3 V as the typical input for several supplies, while other rails use different voltages. Section 5.6 does not expressly state its measurement voltage or temperature. [Official operating conditions](https://documentation.espressif.com/esp32-p4-chip-revision-v1.3_datasheet_en.pdf#page=79).

We therefore treat each tabulated current as a reference input-equivalent current at an assumed 3.3 V. This is suitable for a declared sensitivity scenario; it is not a guaranteed conversion of a measured multi-rail power budget. An electrical reconstruction would require the measurement point, individual rail currents and voltages, and regulator losses. No 25°C measurement condition is asserted for these entries.

For planner-call guest elapsed time `t_guest_ms`, the assigned energy is:

```text
E_scenario_J = P_scenario_W * t_guest_ms / 1000

clocks disabled:       E_J = 0.0002310 * t_guest_ms
main scenario:        E_J = 0.0003036 * t_guest_ms
dual-core data access: E_J = 0.0004059 * t_guest_ms
```

The main scenario is a chosen reference workload, not a characterization of the planner. All three powers remain fixed across scenes and horizons; differences in calculated energy arise from the corresponding guest durations. Their spread is neither a confidence interval nor a physical lower/upper bound. No idle baseline is subtracted.

The datasheet specifically cautions that flash/PSRAM accesses can increase active current; **0.4059 W is not an upper bound**, including for PSRAM-intensive execution. [Table 5-7, footnote 3, page 82](https://documentation.espressif.com/esp32-p4-chip-revision-v1.3_datasheet_en.pdf#page=82).

The result represents assigned **chip interval energy**, not incremental planner-only energy, complete ESP32-P4-EYE board consumption, camera or Nordic modem energy, or total drone consumption. The emulator clock is not calibrated to physical ESP32-P4 execution time, so multiplying it by a reference power does not establish physical joules per decision. Consult `CPU_INSTRUMENTATION.md` for the separate task-accounting and elapsed-time definitions.

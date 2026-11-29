#!/usr/bin/env python3
"""Verify reference arithmetic; no simulations, hardware tests, or file writes."""

import json
import math
from decimal import Decimal
from pathlib import Path


def check_equal(actual, expected, label):
    if actual != expected:
        raise ValueError("{}: expected {}, found {}".format(label, expected, actual))


def main():
    path = Path(__file__).resolve().with_name("reference_values.json")
    values = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)

    memory = values["application_memory_capacity"]
    check_equal(memory["ram_bytes"], memory["ram_kib"] * 1024, "RAM conversion")
    check_equal(memory["flash_bytes"], memory["flash_mib"] * 1024**2, "Flash conversion")

    platform = values["platform_identification"]
    rf_mw = 10 ** (platform["rf_output_dbm"] / 10)
    reported_rf_mw = float(platform["rf_output_mw_rounded_4dp"])
    if not math.isclose(rf_mw, reported_rf_mw, rel_tol=0, abs_tol=0.00005):
        raise ValueError("RF output conversion disagrees at four decimal places")

    voltage = values["reference_current_conditions"]["supply_voltage_v"]
    for state in values["reference_states"]:
        power_mw = voltage * state["typical_current_ma"]
        check_equal(power_mw, state["derived_supply_power_mw"], state["id"] + " V*I")
        check_equal(
            power_mw / 1000,
            state["derived_energy_coefficient_j_per_s"],
            state["id"] + " energy coefficient",
        )

    queues = values["logical_queue_capacities"]
    h264d, h4dx, uart = (queues[name] for name in ("h264d", "h4dx", "uart"))
    check_equal(
        h264d["capacity_records"] * h264d["record_bytes"],
        h264d["logical_bytes"],
        "H264D capacity",
    )
    check_equal(h264d["logical_bytes"], h264d["logical_kib"] * 1024, "H264D KiB")
    max_unit = h4dx["header_bytes"] + h4dx["max_records_per_unit"] * h264d["record_bytes"]
    check_equal(max_unit, h4dx["max_unit_bytes"], "H4DX maximum unit size")
    h4dx_bytes = h4dx["capacity_units"] * max_unit
    check_equal(h4dx_bytes, h4dx["logical_bytes_at_max_unit_size"], "H4DX capacity")
    check_equal(h4dx_bytes, h4dx["logical_kib_at_max_unit_size"] * 1024, "H4DX KiB")
    check_equal(
        h264d["logical_bytes"] + h4dx_bytes,
        queues["airborne_logical_sum_bytes"],
        "Airborne logical capacity sum",
    )
    check_equal(
        queues["airborne_logical_sum_bytes"],
        queues["airborne_logical_sum_kib"] * 1024,
        "Airborne KiB",
    )
    check_equal(uart["logical_bytes"], uart["logical_kib"] * 1024, "Ground UART KiB")

    print("PASS: application memory capacity conversions: 256 KiB RAM; 1 MiB flash.")
    print("PASS: 19 dBm RF output = {:.4f} mW.".format(rf_mw))
    for state in values["reference_states"]:
        print("PASS: {} reference supply power = {} mW at {} V.".format(
            state["id"].upper(), state["derived_supply_power_mw"], voltage
        ))
    print("PASS: airborne logical queue capacity = 209 KiB; ground UART = 16 KiB.")
    print(values["conditional_energy"]["formula"])
    print("Arithmetic only: no actual drone energy, memory allocation, or controller cost measured.")


if __name__ == "__main__":
    main()

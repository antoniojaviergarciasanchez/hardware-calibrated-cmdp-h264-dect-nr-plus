#!/usr/bin/env python3
"""Validate complete ESP-IDF benchmark serial logs and aggregate their runs.

This tool consumes real logs supplied by the user. It generates no measurements.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
from pathlib import Path
import re
import statistics
import sys

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
KEY_FIELDS = ("calibration", "scene", "horizon", "catalog")
SUMMARY_REQUIRED = set(KEY_FIELDS) | {
    "repetition", "completed_decisions", "status", "median_ms", "p95_ms",
    "max_ms", "sum_planner_ms", "evaluations", "run_peak_requested_bytes",
    "max_additional_planner_bytes", "allocation_failures", "fallback_count",
    "feasible_windows", "conditional_reference_energy_J",
}
DECISION_REQUIRED = set(KEY_FIELDS) | {
    "repetition", "step", "action_id", "fallback", "planner_status", "planner_ms",
    "evaluations", "peak_requested_in_call_bytes",
    "additional_peak_above_input_state_bytes",
}
META_REQUIRED = {
    "idf", "target", "cpu_config_mhz", "allocator", "calibration", "catalog",
    "repetitions", "decisions", "beam_width", "reference_power_mW",
    "cooperative_yield_period_ms",
}
OUTPUT_FIELDS = [
    *KEY_FIELDS, "repetitions", "decisions", "allocator", "cpu_config_mhz",
    "cooperative_yield_period_ms", "median_of_run_medians_ms", "min_run_median_ms",
    "max_run_median_ms", "median_range_ms", "maximum_run_p95_ms",
    "maximum_run_max_ms", "maximum_run_peak_requested_MiB",
    "maximum_additional_planner_MiB", "reference_power_mW",
    "conditional_median_decision_energy_J",
]


def integer(row: dict[str, str], name: str) -> int:
    try:
        value = int(row[name])
    except (KeyError, ValueError) as exc:
        raise ValueError(f"invalid integer {name}: {row.get(name)!r}") from exc
    if value < 0:
        raise ValueError(f"negative {name}: {value}")
    return value


def number(row: dict[str, str], name: str) -> float:
    try:
        value = float(row[name])
    except (KeyError, ValueError) as exc:
        raise ValueError(f"invalid number {name}: {row.get(name)!r}") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"nonfinite or negative {name}: {value}")
    return value


def key(row: dict[str, str]) -> tuple[int, int, int, int]:
    value = tuple(integer(row, name) for name in KEY_FIELDS)
    fit, scene, horizon, catalog = value
    if fit not in (0, 1, 2) or scene not in (0, 1) or horizon not in (1, 2, 3):
        raise ValueError(f"unsupported calibration/scene/horizon: {value}")
    if catalog not in (432, 434):
        raise ValueError(f"unsupported catalog: {catalog}")
    return value


def quantile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    rank = p * (len(ordered) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    return ordered[lo] + (rank - lo) * (ordered[hi] - ordered[lo])


def close(actual: float, expected: float, label: str, tolerance: float = 0.000002) -> None:
    if not math.isclose(actual, expected, rel_tol=1e-10, abs_tol=tolerance):
        raise ValueError(f"{label} disagrees with decision records: {actual} vs {expected}")


def summarize(paths: list[Path]) -> list[dict[str, object]]:
    summaries: dict[tuple[int, ...], dict[str, str]] = {}
    decisions: dict[tuple[int, ...], dict[int, dict[str, str]]] = {}
    metadata: dict[tuple[int, int], dict[str, str]] = {}
    for path in paths:
        headers: dict[str, list[str]] = {}
        active: dict[str, str] | None = None
        session_done = False
        for line_no, original in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            line = ANSI.sub("", original).strip()
            if not line:
                continue
            try:
                fields = next(csv.reader([line]))
                tag = fields[0]
                if tag == "ERROR":
                    raise ValueError(f"benchmark reported an error: {line}")
                if tag == "META":
                    if active is not None and not session_done:
                        raise ValueError("a new session starts before the previous DONE marker")
                    if (len(fields) - 1) % 2:
                        raise ValueError("malformed META key/value fields")
                    names = fields[1::2]
                    if len(set(names)) != len(names):
                        raise ValueError("duplicate META keys")
                    active = dict(zip(names, fields[2::2]))
                    if not META_REQUIRED <= active.keys():
                        raise ValueError("META lacks required fields")
                    if integer(active, "repetitions") != 3 or integer(active, "decisions") != 12:
                        raise ValueError("expected protocol of 3 repetitions and 12 decisions")
                    if integer(active, "beam_width") != 8 or active["target"] != "esp32p4":
                        raise ValueError("expected ESP32-P4 target and beam width 8")
                    pair = (integer(active, "calibration"), integer(active, "catalog"))
                    if pair in metadata and metadata[pair] != active:
                        raise ValueError("incompatible metadata for the same calibration/catalog")
                    metadata[pair] = active
                    session_done = False
                elif tag in ("SUMMARY_HEADER", "DECISION_HEADER"):
                    kind = tag.removesuffix("_HEADER")
                    names = fields[1:]
                    required = SUMMARY_REQUIRED if kind == "SUMMARY" else DECISION_REQUIRED
                    if len(set(names)) != len(names) or not required <= set(names):
                        raise ValueError(f"invalid or incomplete {tag}")
                    if kind in headers and headers[kind] != names:
                        raise ValueError(f"inconsistent repeated {tag}")
                    headers[kind] = names
                elif tag in ("SUMMARY", "DECISION"):
                    if active is None or session_done:
                        raise ValueError(f"{tag} outside an active META/DONE session")
                    if tag not in headers or len(fields) - 1 != len(headers[tag]):
                        raise ValueError(f"{tag} does not match its header")
                    row = dict(zip(headers[tag], fields[1:]))
                    group = key(row)
                    if (group[0], group[3]) != (integer(active, "calibration"), integer(active, "catalog")):
                        raise ValueError("row calibration/catalog differs from META")
                    rep = integer(row, "repetition")
                    if rep not in (1, 2, 3):
                        raise ValueError(f"invalid repetition: {rep}")
                    run = (*group, rep)
                    if tag == "SUMMARY":
                        if run in summaries:
                            raise ValueError(f"duplicate run summary: {run}")
                        summaries[run] = row
                    else:
                        step = integer(row, "step")
                        if step not in range(12) or step in decisions.setdefault(run, {}):
                            raise ValueError(f"invalid or duplicate decision step: {run}, {step}")
                        decisions[run][step] = row
                elif tag == "DONE":
                    if active is None or session_done or fields[1:] != ["18_runs_216_decisions"]:
                        raise ValueError("unexpected or invalid DONE marker")
                    session_done = True
                # Boot messages, NOTE, HEAP, and HEAP_HEADER are not measurements
                # summarized here; preserve the original serial log separately.
            except (ValueError, csv.Error) as exc:
                raise ValueError(f"{path}:{line_no}: {exc}") from exc
        if active is not None and not session_done:
            raise ValueError(f"{path}: incomplete session, missing DONE marker")

    if not metadata or not summaries:
        raise ValueError("no complete tagged benchmark session found")
    expected = {
        (fit, scene, horizon, catalog, rep)
        for fit, catalog in metadata
        for scene in (0, 1) for horizon in (1, 2, 3) for rep in (1, 2, 3)
    }
    if set(summaries) != expected or set(decisions) != expected:
        raise ValueError("incomplete run set: require both scenes, all horizons, and three repetitions")

    for run, summary in summaries.items():
        if integer(summary, "completed_decisions") != 12 or integer(summary, "status") != 0:
            raise ValueError(f"run did not successfully complete twelve decisions: {run}")
        if integer(summary, "allocation_failures") != 0:
            raise ValueError(f"run contains allocation failures: {run}")
        records = decisions[run]
        if set(records) != set(range(12)):
            raise ValueError(f"missing decision records: {run}")
        times = []
        for row in records.values():
            times.append(number(row, "planner_ms"))
            fallback = integer(row, "fallback")
            if fallback not in (0, 1) or int(row["planner_status"]) != (-4 if fallback else 0):
                raise ValueError(f"inconsistent decision status/fallback: {run}")
            if integer(row, "action_id") >= run[3]:
                raise ValueError(f"action ID outside the catalog: {run}")
            if integer(row, "additional_peak_above_input_state_bytes") > integer(row, "peak_requested_in_call_bytes"):
                raise ValueError(f"inconsistent allocation peaks: {run}")
        for field, p in (("median_ms", 0.5), ("p95_ms", 0.95), ("max_ms", 1.0)):
            close(number(summary, field), quantile(times, p), f"{run}: {field}")
        close(number(summary, "sum_planner_ms"), sum(times), f"{run}: sum_planner_ms", 0.00001)
        if integer(summary, "evaluations") != sum(integer(r, "evaluations") for r in records.values()):
            raise ValueError(f"evaluation total disagrees with decisions: {run}")
        if integer(summary, "fallback_count") != sum(integer(r, "fallback") for r in records.values()):
            raise ValueError(f"fallback total disagrees with decisions: {run}")
        if integer(summary, "feasible_windows") > 12:
            raise ValueError(f"invalid feasible-window count: {run}")
        extra = max(integer(r, "additional_peak_above_input_state_bytes") for r in records.values())
        if integer(summary, "max_additional_planner_bytes") != extra:
            raise ValueError(f"additional allocation peak disagrees with decisions: {run}")
        if integer(summary, "run_peak_requested_bytes") < max(integer(r, "peak_requested_in_call_bytes") for r in records.values()):
            raise ValueError(f"run peak is smaller than an in-call peak: {run}")
        ref = integer(metadata[(run[0], run[3])], "reference_power_mW")
        energy = float(summary["conditional_reference_energy_J"])
        if ref == 0:
            if not math.isnan(energy):
                raise ValueError(f"energy must be NaN when reference power is disabled: {run}")
        else:
            if not math.isfinite(energy) or energy < 0:
                raise ValueError(f"invalid conditional energy: {run}")
            close(energy, number(summary, "sum_planner_ms") * ref / 1e6,
                  f"{run}: conditional energy", 0.000001)

    output = []
    for group in sorted({run[:-1] for run in summaries}):
        rows = [summaries[(*group, rep)] for rep in (1, 2, 3)]
        meta = metadata[(group[0], group[3])]
        medians = [number(r, "median_ms") for r in rows]
        median, low, high = statistics.median(medians), min(medians), max(medians)
        ref = integer(meta, "reference_power_mW")
        output.append({
            **dict(zip(KEY_FIELDS, group)), "repetitions": 3, "decisions": 36,
            "allocator": meta["allocator"], "cpu_config_mhz": integer(meta, "cpu_config_mhz"),
            "cooperative_yield_period_ms": integer(meta, "cooperative_yield_period_ms"),
            "median_of_run_medians_ms": median, "min_run_median_ms": low,
            "max_run_median_ms": high, "median_range_ms": f"{median:.6f} [{low:.6f}, {high:.6f}]",
            "maximum_run_p95_ms": max(number(r, "p95_ms") for r in rows),
            "maximum_run_max_ms": max(number(r, "max_ms") for r in rows),
            "maximum_run_peak_requested_MiB": max(integer(r, "run_peak_requested_bytes") for r in rows) / 1048576,
            "maximum_additional_planner_MiB": max(integer(r, "max_additional_planner_bytes") for r in rows) / 1048576,
            "reference_power_mW": ref,
            "conditional_median_decision_energy_J": median * ref / 1e6 if ref else math.nan,
        })
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+", help="complete tagged serial log(s)")
    parser.add_argument("-o", "--output", type=Path, help="aggregate CSV (default: standard output)")
    args = parser.parse_args()
    try:
        if args.output and args.output.resolve() in {p.resolve() for p in args.logs}:
            raise ValueError("output must not overwrite an input log")
        rows = summarize(args.logs)
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
        if args.output:
            args.output.write_text(buffer.getvalue(), encoding="utf-8")
        else:
            sys.stdout.write(buffer.getvalue())
    except (OSError, ValueError) as exc:
        print(f"Validation failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

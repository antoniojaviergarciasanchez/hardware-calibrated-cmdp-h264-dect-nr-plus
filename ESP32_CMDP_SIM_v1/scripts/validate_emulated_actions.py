#!/usr/bin/env python3
"""Compare six virtual P4 runs with the archived a0/catalog-432 reference.

Only applied actions and reported transition outcomes are compared. This is not
a comparison of complete planned paths, timing accuracy, CPU load, or energy.
Exit status: 0 = all six pass, 2 = incomplete/pending, 1 = invalid or different.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ABS_TOLERANCE = 1e-6  # Serial output uses nine decimal places for video metrics.
SCENES = {0: "static", 1: "dynamic"}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
FLOAT_FIELDS = {
    "frames_s": "decoded_fps",
    "bitrate_kbps": "bitrate_kbps",
    "estimated_psnr_y_db": "psnr_y_db",
    "mean_model_latency_ms": "latency_ms",
}
DECISION_REQUIRED = {
    "calibration", "repetition", "scene", "horizon", "step", "catalog",
    "action_id", "fallback", "planner_status", "evaluations", "decoded_frames",
    *FLOAT_FIELDS,
}
SUMMARY_REQUIRED = {
    "calibration", "repetition", "scene", "horizon", "catalog",
    "completed_decisions", "status", "evaluations", "allocation_failures",
    "fallback_count", "feasible_windows", *FLOAT_FIELDS,
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reference_rows(path: Path, include_window: bool) -> dict:
    result = {}
    for row in csv.DictReader(io.StringIO(path.read_text())):
        if row["calibration"] != "a0_control" or int(row["catalog_size"]) != 432:
            raise ValueError(f"Unexpected calibration/catalog in {path}")
        scene = {v: k for k, v in SCENES.items()}[row["scenario"]]
        key = (scene, int(row["horizon"]))
        if include_window:
            key += (int(row["window"]) - 1,)
        if key in result:
            raise ValueError(f"Duplicate reference key {key} in {path}")
        result[key] = row
    expected = {(s, h, w) for s in SCENES for h in (1, 2, 3) for w in range(12)}
    if not include_window:
        expected = {(s, h) for s in SCENES for h in (1, 2, 3)}
    if set(result) != expected:
        raise ValueError(f"Reference keys incomplete or unexpected in {path}")
    return result


def action_tuple(row: dict, target_field: str = "bitrate_kbps") -> tuple:
    return (int(row[target_field]), int(row["frame_rate_fps"]),
            int(row["gop_images"]), int(row["aggregation_records"]),
            row["recovery_mode"])


def reference_bool(value: str) -> int:
    if value not in ("True", "False"):
        raise ValueError(f"Unexpected reference boolean: {value}")
    return int(value == "True")


def verify_case(path: Path, scene: int, horizon: int, refs: dict, catalog: list) -> dict:
    result = {
        "scene": SCENES[scene], "horizon": horizon, "serial_file": str(path),
        "status": "pending", "decision_count": 0, "compared_decisions": 0,
        "differences": [], "pending_reasons": [], "max_absolute_differences": {},
    }
    differences = result["differences"]
    pending = result["pending_reasons"]

    def problem(where, field, observed, expected, **extra):
        differences.append(dict(location=where, field=field, observed=observed,
                                expected=expected, **extra))

    def integer(row, field, expected, where):
        try:
            observed = int(row[field])
        except (KeyError, ValueError, TypeError):
            problem(where, field, row.get(field), expected)
            return None
        if observed != expected:
            problem(where, field, observed, expected)
        return observed

    def floating(row, field, expected, where):
        try:
            observed = float(row[field])
            target = float(expected)
        except (KeyError, ValueError, TypeError):
            problem(where, field, row.get(field), expected)
            return
        if not math.isfinite(observed) or not math.isfinite(target):
            if not (math.isnan(observed) and math.isnan(target)):
                problem(where, field, str(observed), str(target))
            return
        delta = abs(observed - target)
        maxima = result["max_absolute_differences"]
        maxima[field] = max(maxima.get(field, 0.0), delta)
        if delta > ABS_TOLERANCE:
            problem(where, field, observed, target, absolute_difference=delta,
                    absolute_tolerance=ABS_TOLERANCE)

    if not path.exists():
        pending.append("Serial log does not exist yet")
        return result
    data = path.read_bytes()
    result["serial_sha256"] = sha256(data)
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\n", "\r")):
        pending.append("Trailing partial line omitted from this snapshot")
        lines.pop()
    headers, decisions, summaries, metadata, selected, done = {}, {}, [], [], [], []
    for line_number, raw in enumerate(lines, 1):
        line = ANSI.sub("", raw).strip()
        try:
            fields = next(csv.reader([line], strict=True))
        except csv.Error as exc:
            if line.startswith(("DECISION", "SUMMARY", "META", "SIM_", "ERROR")):
                problem(f"line {line_number}", "CSV syntax", str(exc), "Valid CSV")
            continue
        if not fields:
            continue
        tag, values = fields[0], fields[1:]
        if tag == "ERROR":
            problem(f"line {line_number}", "ERROR record", values, "No ERROR record")
        elif tag == "META":
            if len(values) % 2 or len(set(values[::2])) != len(values[::2]):
                problem(f"line {line_number}", "META", values, "Unique key/value pairs")
            else:
                metadata.append(dict(zip(values[::2], values[1::2])))
        elif tag in ("SIM_SELECTED", "SIM_DONE"):
            (selected if tag == "SIM_SELECTED" else done).append(values)
        elif tag in ("DECISION_HEADER", "SUMMARY_HEADER"):
            required = DECISION_REQUIRED if tag == "DECISION_HEADER" else SUMMARY_REQUIRED
            if len(set(values)) != len(values) or not required.issubset(values):
                problem(f"line {line_number}", tag, values, sorted(required))
            elif tag in headers and headers[tag] != values:
                problem(f"line {line_number}", tag, values, headers[tag])
            else:
                headers[tag] = values
        elif tag in ("DECISION", "SUMMARY"):
            header = headers.get(tag + "_HEADER")
            if not header or len(header) != len(values):
                problem(f"line {line_number}", tag, len(values),
                        f"Matching {tag}_HEADER and column count")
                continue
            row = dict(zip(header, values))
            if tag == "SUMMARY":
                summaries.append(row)
            else:
                try:
                    step = int(row["step"])
                except (KeyError, ValueError):
                    problem(f"line {line_number}", "step", row.get("step"), "Integer 0..11")
                    continue
                if step in decisions or step not in range(12):
                    problem(f"line {line_number}", "step", step, "Unique integer 0..11")
                    continue
                decisions[step] = row

    result["decision_count"] = len(decisions)
    for label, records, expected in (("META", metadata, None),
                                     ("SIM_SELECTED", selected, [str(scene), str(horizon)]),
                                     ("SIM_DONE", done, [str(scene), str(horizon), "1_run_12_decisions"])):
        if not records:
            pending.append(f"Missing {label}")
        elif len(records) != 1:
            problem(label, "record count", len(records), 1)
        elif expected is not None and records[0] != expected:
            problem(label, "values", records[0], expected)
    if metadata:
        for field, target in (("calibration", 0), ("catalog", 432), ("decisions", 12),
                              ("beam_width", 8), ("runs_per_instance", 1)):
            integer(metadata[0], field, target, "META")
        if metadata[0].get("target") != "esp32p4":
            problem("META", "target", metadata[0].get("target"), "esp32p4")
    missing_steps = sorted(set(range(12)) - decisions.keys())
    if missing_steps:
        pending.append(f"Missing decision steps: {missing_steps}")
    if not summaries:
        pending.append("Missing SUMMARY")
    elif len(summaries) != 1:
        problem("SUMMARY", "record count", len(summaries), 1)
    if done and (missing_steps or not summaries):
        problem("SIM_DONE", "completion", "Incomplete records despite completion marker",
                "12 decisions and one SUMMARY")

    for step, row in sorted(decisions.items()):
        where = f"decision step {step}"
        key = (scene, horizon, step)
        trajectory, decision = refs["trajectories"][key], refs["decisions"][key]
        for field, target in (("calibration", 0), ("repetition", 1), ("scene", scene),
                              ("horizon", horizon), ("catalog", 432)):
            integer(row, field, target, where)
        expected_action = action_tuple(trajectory, "selected_target_bitrate_kbps")
        expected_id = catalog.index(expected_action)
        observed_id = integer(row, "action_id", expected_id, where)
        if observed_id != expected_id:
            problem(where, "selected_action", list(catalog[observed_id])
                    if observed_id is not None and 0 <= observed_id < len(catalog) else None,
                    list(expected_action))
        fallback = reference_bool(decision["fallback_used"])
        integer(row, "fallback", fallback, where)
        integer(row, "planner_status", -4 if fallback else 0, where)
        integer(row, "evaluations", int(decision["candidate_evaluations"]), where)
        integer(row, "decoded_frames", int(trajectory["decoded_images"]), where)
        for serial_field, reference_field in FLOAT_FIELDS.items():
            floating(row, serial_field, trajectory[reference_field], where)
        result["compared_decisions"] += 1

    summary_ref = refs["summary"][(scene, horizon)]
    if summaries:
        row = summaries[0]
        for field, target in (("calibration", 0), ("repetition", 1), ("scene", scene),
                              ("horizon", horizon), ("catalog", 432),
                              ("completed_decisions", 12), ("status", 0),
                              ("allocation_failures", 0),
                              ("evaluations", int(summary_ref["candidate_evaluations"])),
                              ("fallback_count", int(summary_ref["fallback_decisions"])),
                              ("feasible_windows", int(summary_ref["feasible_windows"]))):
            integer(row, field, target, "SUMMARY")
        for serial_field, reference_field in FLOAT_FIELDS.items():
            floating(row, serial_field, summary_ref[reference_field], "SUMMARY")
        if not missing_steps:
            try:
                decoded_total = sum(int(row["decoded_frames"]) for row in decisions.values())
                if decoded_total != int(summary_ref["decoded_images"]):
                    problem("decision totals", "decoded_frames", decoded_total,
                            int(summary_ref["decoded_images"]))
            except (KeyError, ValueError):
                problem("decision totals", "decoded_frames", "Invalid value", "Integers")
    result["status"] = "fail" if differences else "pending" if pending else "pass"
    return result


def validate(root: Path) -> dict:
    reference_dir = root / "reference/results/a0_control_catalog432"
    files = {name: reference_dir / f"{name}.csv" for name in ("decisions", "trajectories", "summary")}
    refs = {name: reference_rows(path, name != "summary") for name, path in files.items()}
    catalog_file = root / "reference/catalog_434.json"
    catalog = [action_tuple(row) for row in json.loads(catalog_file.read_text())[:432]]
    if len(catalog) != 432 or len(set(catalog)) != 432:
        raise ValueError("Expected 432 unique original catalog actions")
    cases = [verify_case(root / "logs" / f"{SCENES[s]}_H{h}_serial.txt", s, h, refs, catalog)
             for s in SCENES for h in (1, 2, 3)]
    status = "fail" if any(c["status"] == "fail" for c in cases) else (
        "pending" if any(c["status"] == "pending" for c in cases) else "pass")
    return {
        "schema_version": 1, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": status, "calibration": "a0_control", "catalog_size": 432,
        "expected_cases": 6, "expected_decisions": 72,
        "compared_decisions": sum(c["compared_decisions"] for c in cases),
        "absolute_tolerance": ABS_TOLERANCE, "relative_tolerance": 0,
        "scope": "Applied actions, evaluation counts, decoded frames, video metrics and run summaries only",
        "excluded": ["Unapplied planned paths", "Timing accuracy", "CPU-use accuracy", "Energy accuracy",
                     "Physical camera or radio measurements"],
        "reference_sha256": {str(p.relative_to(root)): sha256(p.read_bytes())
                             for p in [*files.values(), catalog_file]},
        "cases": cases,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="Simulation package root")
    parser.add_argument("--output", type=Path, help="Default: ROOT/results/action_parity.json")
    args = parser.parse_args()
    root = args.root.resolve()
    output = args.output or root / "results/action_parity.json"
    try:
        report = validate(root)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        report = {"schema_version": 1, "status": "fail", "error": str(exc)}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    for case in report.get("cases", []):
        print(f'{case["scene"]}/H{case["horizon"]}: {case["status"]}; '
              f'{case["compared_decisions"]}/12 decisions; {len(case["differences"])} differences')
        for item in case["differences"]:
            print(f'  {item["location"]}: {item["field"]}: '
                  f'observed={item["observed"]!r}; expected={item["expected"]!r}')
        for reason in case["pending_reasons"]:
            print(f"  Pending: {reason}")
    if "error" in report:
        print(f'Validation failed: {report["error"]}')
    print(f'Overall: {report["status"]}; report: {output}')
    return {"pass": 0, "fail": 1, "pending": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())

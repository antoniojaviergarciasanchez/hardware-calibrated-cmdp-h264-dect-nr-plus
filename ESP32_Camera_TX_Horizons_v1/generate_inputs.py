#!/usr/bin/env python3
"""Replay archived actions to export synthetic encoded-image transport inputs.

Requires Python >= 3.10 and the supplied reference directory. No planner is
executed and no reference file is changed. The model's capture_s is exported as
synthetic H.264 availability time; sensor capture/encoding duration is unknown.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
import sys
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

DEFAULT_REFERENCE = Path(__file__).resolve().parent / "reference"
FLOAT_TOLERANCE = 1e-8
ACTION_FIELDS = ("bitrate_kbps", "frame_rate_fps", "gop_images", "aggregation_records", "recovery_mode")
STAGE_NAMES = ("source_SPI", "offered_H4DX_service", "receiver_UART")


def read_json(path):
    return json.loads(path.read_text())


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def quantile(values, p):
    ordered = sorted(values)
    at = p * (len(ordered) - 1)
    lower = math.floor(at)
    upper = math.ceil(at)
    return ordered[lower] + (at - lower) * (ordered[upper] - ordered[lower])


def distribution(values):
    return {"mean": statistics.mean(values), "p95": quantile(values, 0.95), "max": max(values)}


def export(reference: Path) -> tuple[dict, dict]:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(reference / "reproducibility/src"))
    from dect_cmdp import reference_dynamics_fixed_extension as model
    from dect_cmdp.model import Action

    expected_module = (reference / "reproducibility/src/dect_cmdp/reference_dynamics_fixed_extension.py").resolve()
    if Path(model.__file__).resolve() != expected_module:
        raise ValueError("A different reference module is already imported")
    paper_file = reference / "reproducibility/configs/paper_config.json"
    design_file = reference / "inputs/resolved_design.json"
    hardware_file = reference / "reproducibility/data/hardware/aggregate_measurements.csv"
    result_dir = reference / "results/a0_control_catalog432"
    paper, design = read_json(paper_file), read_json(design_file)
    scenes = model.identify_aggregate_parameters(read_csv(hardware_file), paper)
    trajectories = read_csv(result_dir / "trajectories.csv")
    summaries = read_csv(result_dir / "summary.csv")
    decisions = read_csv(result_dir / "decisions.csv")
    catalog = read_json(reference / "catalog_434.json")[:432]
    if len(catalog) != 432:
        raise ValueError("Original action catalog is incomplete")
    if len(trajectories) != 72 or len(decisions) != 72 or len(summaries) != 6:
        raise ValueError("Expected 72 trajectory rows, 72 decisions and six summaries")
    for row in trajectories + decisions + summaries:
        if row["calibration"] != "a0_control" or int(row["catalog_size"]) != 432:
            raise ValueError("Input rows must use a0_control and catalog 432")
    dependencies = [paper_file, design_file, hardware_file, reference / "catalog_434.json",
                    result_dir / "trajectories.csv", result_dir / "decisions.csv",
                    result_dir / "summary.csv", expected_module,
                    reference / "reproducibility/src/dect_cmdp/model.py",
                    reference / "reproducibility/src/dect_cmdp/reference_reward.py"]
    source_hashes = {str(path.relative_to(reference)): digest(path) for path in dependencies}
    cases, checks = [], []
    max_csv_difference = 0.0

    def check_float(observed, expected, label):
        nonlocal max_csv_difference
        difference = abs(float(observed) - float(expected))
        if not math.isfinite(difference) or difference > FLOAT_TOLERANCE:
            raise ValueError(f"{label}: {observed} differs from {expected} by {difference}")
        max_csv_difference = max(max_csv_difference, difference)

    for scene in scenes:
        for horizon in (1, 2, 3):
            rows = sorted((r for r in trajectories if r["scenario"] == scene.name and int(r["horizon"]) == horizon),
                          key=lambda r: int(r["window"]))
            if [int(row["window"]) for row in rows] != list(range(1, 13)):
                raise ValueError(f"Missing or duplicate windows for {scene.name}/H{horizon}")
            summary_rows = [r for r in summaries if r["scenario"] == scene.name and int(r["horizon"]) == horizon]
            if len(summary_rows) != 1:
                raise ValueError("Missing or duplicate summary")
            summary_reference = summary_rows[0]
            selected_decisions = [r for r in decisions if r["scenario"] == scene.name and int(r["horizon"]) == horizon]
            if sorted(int(r["window"]) for r in selected_decisions) != list(range(1, 13)):
                raise ValueError("Missing or duplicate archived decisions")
            plain, traced = model.ChainState(), model.ChainState()
            jobs, stage_work = {}, {}
            action_rows, outcomes = [], []
            active_window = 0

            def profile(frame, event, returned):
                if frame.f_code.co_filename != model.__file__ or event != "return":
                    return
                local = frame.f_locals
                if frame.f_code.co_name == "work_s":
                    stage_work[local["job"].image_id, local["stage"]] = returned
                elif frame.f_code.co_name == "admit":
                    if returned is not True:
                        raise ValueError("Unexpected modeled rejection in archived lossless trajectories")
                    job, stage = local["job"], local["stage"]
                    if stage == 0:
                        if job.image_id in jobs:
                            raise ValueError("Duplicate generated image identifier")
                        jobs[job.image_id] = {
                            "image_id": job.image_id, "reference_id": job.reference_id,
                            "origin_window": active_window,
                            "capture_s": job.capture_s, "time_s": job.capture_s,
                            "encoded_bytes": job.encoded_bytes, "bytes": job.encoded_bytes,
                            "is_idr": job.is_idr, "idr": job.is_idr,
                            "records": job.records, "units": job.units,
                            "aggregation": job.aggregation, "estimated_psnr_y_db": job.psnr_y_db,
                            "stage_events": [],
                        }
                    if job.image_id not in jobs:
                        raise ValueError("Downstream admission has no generated image")
                    work = stage_work[job.image_id, stage]
                    at, finish = local["at"], local["finish"]
                    start = finish - work
                    wait = start - at
                    if wait < -1e-10:
                        raise ValueError("Negative queue waiting time")
                    jobs[job.image_id]["stage_events"].append({
                        "stage": stage, "name": STAGE_NAMES[stage],
                        "admitted_at_s": at, "work_s": work,
                        "service_start_s": start, "wait_s": max(0.0, wait), "finish_s": finish,
                    })

            for row in rows:
                active_window = int(row["window"])
                action = Action(int(row["selected_target_bitrate_kbps"]), int(row["frame_rate_fps"]),
                                int(row["gop_images"]), int(row["aggregation_records"]), row["recovery_mode"])
                if asdict(action) not in catalog:
                    raise ValueError("Archived action is outside the original catalog")
                dt = scene.duration_s / 12
                clock = max(paper["video"]["target_fps"], action.frame_rate_fps)
                plain = replace(plain, next_tick=math.ceil(plain.time_s * clock - model.EPS))
                traced = replace(traced, next_tick=math.ceil(traced.time_s * clock - model.EPS))
                before_s = plain.time_s
                plain, plain_outcome = model.transition(plain, action, scene, paper, design, dt)
                previous_profile = sys.getprofile()
                sys.setprofile(profile)
                try:
                    traced, traced_outcome = model.transition(traced, action, scene, paper, design, dt)
                finally:
                    sys.setprofile(previous_profile)
                if asdict(plain) != asdict(traced) or plain_outcome != traced_outcome:
                    raise ValueError("Instrumentation changed state or outcome")
                for name, value in plain_outcome.items():
                    if name in ("cpu_cost", "cpu_cost_kind"):
                        continue  # The archived planner adds its candidate-budget fraction.
                    if name == "drops":
                        if value != json.loads(row["drops_json"]):
                            raise ValueError("Drop counters differ from archived CSV")
                    elif name in row:
                        if isinstance(value, (int, float)):
                            check_float(value, row[name], f"{scene.name}/H{horizon}/window{active_window}/{name}")
                        elif str(value) != row[name]:
                            raise ValueError(f"CSV text differs for {name}")
                outcomes.append(plain_outcome)
                action_rows.append({"window": active_window, "start_s": before_s, "end_s": plain.time_s,
                                    "catalog_action_id": catalog.index(asdict(action)), **asdict(action)})

            job_rows = [jobs[key] for key in sorted(jobs)]
            image_count = sum(row["decoded_images"] for row in outcomes)
            if len(job_rows) != image_count or image_count != int(summary_reference["decoded_images"]):
                raise ValueError("Generated/decoded image counts differ")
            if any([event["stage"] for event in job["stage_events"]] != [0, 1, 2] for job in job_rows):
                raise ValueError("Incomplete or duplicated stage history")
            if any(job["stage_events"][2]["finish_s"] >= scene.duration_s for job in job_rows):
                raise ValueError("A generated job is unfinished at the recording boundary")
            if any(plain_outcome["drops"] for plain_outcome in outcomes):
                raise ValueError("Unexpected drops")
            if plain.source or plain.radio or plain.uart:
                raise ValueError("Unexpected jobs pending at the final boundary")
            encoded_bytes = sum(job["encoded_bytes"] for job in job_rows)
            duration = scene.duration_s
            offset = design["execution"]["latency_offset_ms"]
            radio_elapsed = [1000 * (job["stage_events"][1]["finish_s"] - job["time_s"]) for job in job_rows]
            uart_elapsed = [1000 * (job["stage_events"][2]["finish_s"] - job["time_s"]) for job in job_rows]
            aggregate = {
                "decoded_images": image_count, "decoded_fps": image_count / duration,
                "bitrate_kbps": 8 * encoded_bytes / (1000 * duration),
                "psnr_y_db": statistics.mean(job["estimated_psnr_y_db"] for job in job_rows),
                "latency_ms": statistics.mean(uart_elapsed) + offset,
            }
            for field, value in aggregate.items():
                check_float(value, summary_reference[field], f"{scene.name}/H{horizon}/summary/{field}")
            stage_summary = []
            for stage, name in enumerate(STAGE_NAMES):
                work = [job["stage_events"][stage]["work_s"] for job in job_rows]
                wait = [job["stage_events"][stage]["wait_s"] for job in job_rows]
                stage_summary.append({"stage": stage, "name": name, "sum_work_s": sum(work),
                                      "mean_work_ms": 1000 * statistics.mean(work),
                                      "mean_wait_ms": 1000 * statistics.mean(wait),
                                      "service_busy_fraction": sum(work) / duration})
            summary = {
                **aggregate, "encoded_bytes": encoded_bytes,
                "mean_image_bytes": encoded_bytes / image_count,
                "image_size_range_bytes": [min(job["bytes"] for job in job_rows), max(job["bytes"] for job in job_rows)],
                "idr_images": sum(job["is_idr"] for job in job_rows),
                "records": sum(job["records"] for job in job_rows),
                "units": sum(job["units"] for job in job_rows),
                "h4dx_padded_bytes": sum(job["units"] * (8 + 64 * job["aggregation"]) for job in job_rows),
                "capture_to_radio_finish_ms_no_offset": distribution(radio_elapsed),
                "capture_to_uart_finish_ms_no_offset": distribution(uart_elapsed),
                "latency_offset_ms": offset, "stages": stage_summary,
                "candidate_evaluations_archived": int(summary_reference["candidate_evaluations"]),
            }
            action_counts = Counter(tuple(action[field] for field in ACTION_FIELDS) for action in action_rows)
            cases.append({"scene": scene.name, "horizon": horizon, "duration_s": duration,
                          "decision_interval_s": duration / 12, "actions": action_rows,
                          "action_window_counts": [{**dict(zip(ACTION_FIELDS, action)), "windows": count}
                                                   for action, count in action_counts.items()],
                          "jobs": job_rows, "summary": summary})
            checks.append({"scene": scene.name, "horizon": horizon, "windows": 12,
                           "states_and_outcomes_identical_with_and_without_trace": True,
                           "window_outcomes_match_archived_csv": True,
                           "summary_matches_archived_csv": True,
                           "all_generated_jobs_decoded": True, "jobs": image_count})

    data = {
        "schema_version": 1, "provenance": "Synthetic encoded-image arrivals from replay of archived selected actions",
        "calibration": "a0_control", "catalog_size": 432, "reference_directory": str(reference),
        "time_semantics": {
            "time_s_and_capture_s": "The same source-event instant in the reference model, treated as synthetic availability of a complete H.264 image for transport",
            "camera_capture_duration_s": None, "h264_encoding_duration_s": None,
            "physical_capture_to_transmit_duration_s": None,
            "stages": list(STAGE_NAMES),
            "offered_H4DX_service": "A declared 450-kbit/s service model, not measured physical RF airtime",
            "receiver_UART": "Downstream receiver-side serialization, not part of onboard transmit completion",
            "latency_offset": "One pooled calibration offset; its constituent physical delays are not identifiable here",
            "planner_time": "Excluded: one decision controls a full window; planner cost is not repeated for every image",
        },
        "model_parameters": {"paper": paper, "design": design, "scenes": [asdict(scene) for scene in scenes]},
        "reference_sha256": source_hashes, "cases": cases,
    }
    verification = {
        "status": "pass", "cases": checks, "transitions_replayed": 72,
        "instrumented_and_plain_transition_calls": 144,
        "source_files_modified": False, "planner_executed": False,
        "float_absolute_tolerance": FLOAT_TOLERANCE,
        "maximum_absolute_csv_difference": max_csv_difference,
        "reference_sha256": source_hashes,
        "scope": "Reproduction of archived selected-action transitions and synthetic image arrivals; no new hardware observations",
    }
    return data, verification


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=DEFAULT_REFERENCE, help="Reference directory containing inputs/, results/ and reproducibility/")
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args()
    data, verification = export(args.reference.resolve())
    args.output_dir.mkdir(parents=True, exist_ok=True)
    input_file = args.output_dir / "synthetic_inputs.json"
    input_file.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    verification["synthetic_inputs_sha256"] = digest(input_file)
    (args.output_dir / "input_verification.json").write_text(json.dumps(verification, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"status": "pass", "cases": len(data["cases"]),
                      "jobs": sum(len(case["jobs"]) for case in data["cases"]),
                      "transitions": verification["transitions_replayed"],
                      "maximum_absolute_csv_difference": verification["maximum_absolute_csv_difference"]}))


if __name__ == "__main__":
    main()

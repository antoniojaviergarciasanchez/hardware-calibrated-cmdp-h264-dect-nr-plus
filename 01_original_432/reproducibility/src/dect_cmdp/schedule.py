from dataclasses import asdict
from itertools import product
from pathlib import Path
from statistics import fmean
from typing import Callable, Iterable

from .io import load_json, read_csv, write_csv, write_json
from .model import Action
from .paths import CONFIG, RESULT_METRICS, RESULT_TABLES, SCHEDULE_TRACE


def action_catalog(config_path: Path = CONFIG) -> list[Action]:
    values = load_json(config_path)["action_space"]
    return [
        Action(*parts)
        for parts in product(
            values["bitrate_kbps"],
            values["frame_rate_fps"],
            values["gop_images"],
            values["aggregation_records"],
            values["recovery_mode"],
        )
    ]


def select_highest_reward_feasible_action(
    actions: Iterable[Action],
    transition: Callable[[Action], dict[str, float]],
    reward: Callable[[Action, dict[str, float]], float],
    latency_max_ms: float,
    queue_pressure_max: float,
    cpu_cost_max: float,
) -> tuple[Action, dict[str, float], int]:
    best = None
    evaluated = 0
    for action in actions:
        outcome = transition(action)
        evaluated += 1
        feasible = (
            outcome["latency_ms"] <= latency_max_ms
            and outcome["queue_pressure"] <= queue_pressure_max
            and outcome["decodable"] >= 1.0
            and outcome["cpu_cost"] <= cpu_cost_max
        )
        if not feasible:
            continue
        candidate = (reward(action, outcome), -outcome["queue_pressure"], -outcome["video_age_ms"], action, outcome)
        if best is None or candidate[:3] > best[:3]:
            best = candidate
    if best is None:
        raise RuntimeError("the feasible action set is empty")
    return best[3], best[4], evaluated


def reported_schedule_metrics(schedule_path: Path = SCHEDULE_TRACE) -> tuple[list[dict], dict]:
    rows = read_csv(schedule_path)
    threshold_ms = float(load_json(CONFIG)["constraints"]["latency_max_ms"])
    summary = {
        "epochs": len(rows),
        "catalog_size": len(action_catalog()),
        "candidate_evaluations": len(rows) * len(action_catalog()),
        "fixed_mean_latency_ms": fmean(float(row["fixed_latency_ms"]) for row in rows),
        "schedule_mean_latency_ms": fmean(float(row["schedule_latency_ms"]) for row in rows),
        "fixed_mean_psnr_y_db": fmean(float(row["fixed_psnr_y_db"]) for row in rows),
        "schedule_mean_psnr_y_db": fmean(float(row["schedule_psnr_y_db"]) for row in rows),
        "fixed_latency_violation_percent": 100.0 * sum(float(row["fixed_latency_ms"]) > threshold_ms for row in rows) / len(rows),
        "schedule_latency_violation_percent": 100.0 * sum(float(row["schedule_latency_ms"]) > threshold_ms for row in rows) / len(rows),
    }
    return rows, summary


def validate_reported_actions(rows: Iterable[dict]) -> None:
    allowed = set(action_catalog())
    for row in rows:
        action = Action(
            int(row["target_bitrate_kbps"]),
            int(row["target_fps"]),
            int(row["gop_images"]),
            int(row["aggregation_records"]),
            str(row["recovery_mode"]),
        )
        if action not in allowed:
            raise ValueError(f"reported action outside catalog: {asdict(action)}")
        if float(row["schedule_latency_ms"]) > 500.0:
            raise ValueError(f"reported schedule violates latency at t={row['time_s']}")


def save_schedule_results() -> dict:
    rows, summary = reported_schedule_metrics()
    validate_reported_actions(rows)
    write_csv(RESULT_TABLES / "deterministic_schedule.csv", rows)
    write_json(RESULT_METRICS / "schedule_summary.json", summary)
    return summary


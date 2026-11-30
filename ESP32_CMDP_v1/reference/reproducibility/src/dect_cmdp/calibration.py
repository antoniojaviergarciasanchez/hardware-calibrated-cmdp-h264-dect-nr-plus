from dataclasses import dataclass
from math import sqrt
from pathlib import Path
from typing import Iterable

from .io import read_csv, write_csv, write_json
from .paths import CALIBRATION_OUTPUTS, HARDWARE_AGGREGATES, RESULT_METRICS, RESULT_TABLES


METRICS = ("decoded_fps", "bitrate_kbps", "psnr_y_db", "latency_ms")


@dataclass
class RunningMoments:
    count: int = 0
    mean: float = 0.0
    m2: float = 0.0

    def update(self, value: float) -> None:
        delta = value - self.mean
        self.count += 1
        self.mean += delta / self.count
        self.m2 += delta * (value - self.mean)

    @property
    def variance(self) -> float:
        return self.m2 / (self.count - 1) if self.count > 1 else 0.0

    @property
    def standard_deviation(self) -> float:
        return sqrt(self.variance)


def class_conditional_moments(rows: Iterable[dict]) -> dict[tuple[str, str], RunningMoments]:
    moments: dict[tuple[str, str], RunningMoments] = {}
    for row in rows:
        key = (str(row["scenario"]), str(row["image_class"]))
        moments.setdefault(key, RunningMoments()).update(float(row["encoded_size_bytes"]))
    return moments


def h4dx_reliability(ok: int, missing: int, crc_rejected: int) -> float:
    total = ok + missing + crc_rejected
    if total <= 0:
        raise ValueError("at least one H4DX outcome is required")
    return ok / total


def effective_service_bps(validated_sizes_bytes: Iterable[int], window_duration_s: float) -> float:
    if window_duration_s <= 0:
        raise ValueError("window_duration_s must be positive")
    return 8.0 * sum(validated_sizes_bytes) / window_duration_s


def aggregate_calibration(
    hardware_path: Path = HARDWARE_AGGREGATES,
    model_path: Path = CALIBRATION_OUTPUTS,
) -> tuple[list[dict], dict]:
    hardware = {row["scenario"]: row for row in read_csv(hardware_path)}
    model = {row["scenario"]: row for row in read_csv(model_path)}
    if set(hardware) != set(model):
        raise ValueError("hardware and model scenarios differ")

    residuals: list[dict] = []
    squared_sum = 0.0
    max_abs = -1.0
    max_key = None
    for scenario in sorted(hardware):
        for metric in METRICS:
            measured = float(hardware[scenario][metric])
            predicted = float(model[scenario][metric])
            residual = (predicted - measured) / measured
            residuals.append(
                {
                    "scenario": scenario,
                    "metric": metric,
                    "hardware": measured,
                    "model": predicted,
                    "signed_residual": residual,
                    "absolute_residual_percent": 100.0 * abs(residual),
                }
            )
            squared_sum += residual**2
            if abs(residual) > max_abs:
                max_abs = abs(residual)
                max_key = (scenario, metric)

    summary = {
        "j_cal": squared_sum,
        "max_absolute_residual": max_abs,
        "max_absolute_residual_percent": 100.0 * max_abs,
        "max_residual_scenario": max_key[0],
        "max_residual_metric": max_key[1],
        "hardware_scope": "scenario-level aggregate measurements",
    }
    return residuals, summary


def save_calibration_results() -> dict:
    residuals, summary = aggregate_calibration()
    write_csv(RESULT_TABLES / "calibration_residuals.csv", residuals)
    write_json(RESULT_METRICS / "calibration_summary.json", summary)
    return summary


from dataclasses import dataclass
from math import sqrt
from pathlib import Path
from statistics import fmean

from .io import read_csv, write_csv, write_json
from .paths import RESULT_METRICS, RESULT_TABLES, SCHEDULE_TRACE


@dataclass(frozen=True)
class LinearFit:
    intercept: float
    slope: float
    r_squared: float
    slope_standard_error: float

    def predict(self, x: float) -> float:
        return self.intercept + self.slope * x


def ordinary_least_squares(x: list[float], y: list[float]) -> LinearFit:
    if len(x) != len(y) or len(x) < 3:
        raise ValueError("x and y must have equal length of at least three")
    x_bar, y_bar = fmean(x), fmean(y)
    sxx = sum((value - x_bar) ** 2 for value in x)
    sxy = sum((a - x_bar) * (b - y_bar) for a, b in zip(x, y))
    slope = sxy / sxx
    intercept = y_bar - slope * x_bar
    predicted = [intercept + slope * value for value in x]
    residual_ss = sum((actual - estimate) ** 2 for actual, estimate in zip(y, predicted))
    total_ss = sum((actual - y_bar) ** 2 for actual in y)
    r_squared = 1.0 - residual_ss / total_ss if total_ss else 1.0
    slope_se = sqrt((residual_ss / (len(x) - 2)) / sxx)
    return LinearFit(intercept, slope, r_squared, slope_se)


def _violation_percent(values: list[float], threshold: float = 500.0) -> float:
    return 100.0 * sum(value > threshold for value in values) / len(values)


def qarc_inspired_sensitivity(schedule_path: Path = SCHEDULE_TRACE) -> tuple[list[dict], dict]:
    rows = read_csv(schedule_path)
    demand = [float(row["encoded_bitrate_demand_kbps"]) for row in rows]
    series = {
        "ro_queue_pressure": [float(row["fixed_queue_pressure"]) for row in rows],
        "ro_latency_ms": [float(row["fixed_latency_ms"]) for row in rows],
        "ro_psnr_y_db": [float(row["fixed_psnr_y_db"]) for row in rows],
        "fa_latency_ms": [float(row["schedule_latency_ms"]) for row in rows],
        "fa_psnr_y_db": [float(row["schedule_psnr_y_db"]) for row in rows],
    }
    fits = {name: ordinary_least_squares(demand, values) for name, values in series.items()}

    table = []
    for perturbation in (-0.10, 0.0, 0.10):
        perturbed = [(1.0 + perturbation) * value for value in demand]
        predictions = {name: [fit.predict(value) for value in perturbed] for name, fit in fits.items()}
        table.append(
            {
                "perturbation_percent": int(100 * perturbation),
                "mean_bitrate_kbps": fmean(perturbed),
                "ro_mean_queue_pressure": fmean(predictions["ro_queue_pressure"]),
                "ro_mean_latency_ms": fmean(predictions["ro_latency_ms"]),
                "ro_mean_psnr_y_db": fmean(predictions["ro_psnr_y_db"]),
                "ro_latency_violation_percent": _violation_percent(predictions["ro_latency_ms"]),
                "fa_mean_latency_ms": fmean(predictions["fa_latency_ms"]),
                "fa_mean_psnr_y_db": fmean(predictions["fa_psnr_y_db"]),
                "fa_latency_violation_percent": _violation_percent(predictions["fa_latency_ms"]),
            }
        )

    latency_reduction = 100.0 * (1.0 - fits["fa_latency_ms"].slope / fits["ro_latency_ms"].slope)
    quality_reduction = 100.0 * (
        1.0 - abs(fits["fa_psnr_y_db"].slope) / abs(fits["ro_psnr_y_db"].slope)
    )
    summary = {
        "ro_latency_slope_ms_per_kbps": fits["ro_latency_ms"].slope,
        "fa_latency_slope_ms_per_kbps": fits["fa_latency_ms"].slope,
        "latency_sensitivity_reduction_percent": latency_reduction,
        "ro_latency_r_squared": fits["ro_latency_ms"].r_squared,
        "fa_latency_r_squared": fits["fa_latency_ms"].r_squared,
        "ro_psnr_slope_db_per_kbps": fits["ro_psnr_y_db"].slope,
        "fa_psnr_slope_db_per_kbps": fits["fa_psnr_y_db"].slope,
        "psnr_sensitivity_magnitude_reduction_percent": quality_reduction,
        "fa_psnr_r_squared": fits["fa_psnr_y_db"].r_squared,
    }
    return table, summary


def save_sensitivity_results() -> dict:
    table, summary = qarc_inspired_sensitivity()
    write_csv(RESULT_TABLES / "qarc_inspired_sensitivity.csv", table)
    write_json(RESULT_METRICS / "qarc_inspired_summary.json", summary)
    return summary


from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs" / "paper_config.json"
HARDWARE_AGGREGATES = ROOT / "data" / "hardware" / "aggregate_measurements.csv"
CALIBRATION_OUTPUTS = ROOT / "data" / "model" / "calibration_outputs.csv"
FIXED_TRAJECTORIES = ROOT / "data" / "model" / "fixed_point_trajectories.csv"
SCHEDULE_TRACE = ROOT / "data" / "model" / "schedule_trace.csv"
QARC_ASSUMPTIONS = ROOT / "data" / "literature" / "original_qarc_assumptions.csv"
RESULT_FIGURES = ROOT / "results" / "figures"
RESULT_TABLES = ROOT / "results" / "tables"
RESULT_METRICS = ROOT / "results" / "metrics"


def ensure_result_directories() -> None:
    for path in (RESULT_FIGURES, RESULT_TABLES, RESULT_METRICS):
        path.mkdir(parents=True, exist_ok=True)


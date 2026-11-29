import argparse

from .calibration import save_calibration_results
from .plots import generate_all_figures
from .qarc import save_original_qarc_results
from .schedule import save_schedule_results
from .sensitivity import save_sensitivity_results


def reproduce_all() -> None:
    calibration = save_calibration_results()
    schedule = save_schedule_results()
    sensitivity = save_sensitivity_results()
    qarc = save_original_qarc_results()
    generate_all_figures()
    print(f"Maximum absolute calibration residual: {calibration['max_absolute_residual_percent']:.3f}%")
    print(f"Schedule candidate evaluations: {schedule['candidate_evaluations']}")
    print(f"Latency-sensitivity reduction: {sensitivity['latency_sensitivity_reduction_percent']:.3f}%")
    print(f"Original-QARC/CMDP input-count ratio: {qarc['visual_to_state_input_count_ratio']:.0f}:1")


def main() -> None:
    parser = argparse.ArgumentParser(description="Reproduce the paper results and figures.")
    parser.add_argument("command", nargs="?", choices=("all", "calibrate", "schedule", "sensitivity", "qarc", "figures"), default="all")
    args = parser.parse_args()
    commands = {
        "all": reproduce_all,
        "calibrate": save_calibration_results,
        "schedule": save_schedule_results,
        "sensitivity": save_sensitivity_results,
        "qarc": save_original_qarc_results,
        "figures": generate_all_figures,
    }
    commands[args.command]()


if __name__ == "__main__":
    main()


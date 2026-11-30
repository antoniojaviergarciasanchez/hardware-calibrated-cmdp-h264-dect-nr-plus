from pathlib import Path

from .io import read_csv, write_csv, write_json
from .paths import QARC_ASSUMPTIONS, RESULT_METRICS, RESULT_TABLES


def original_qarc_workload(assumptions_path: Path = QARC_ASSUMPTIONS) -> dict:
    values = {row["quantity"]: float(row["value"]) for row in read_csv(assumptions_path)}
    per_epoch = int(values["vqpn_frames_per_epoch"] * values["vqpn_width"] * values["vqpn_height"] * values["vqpn_channels"])
    epochs = int(values["evaluation_epochs"])
    qarc_total = per_epoch * epochs
    cmdp_total = int(values["cmdp_state_components"] * epochs)
    candidates = int(values["cmdp_actions_per_epoch"] * epochs)
    return {
        "epochs": epochs,
        "qarc_visual_values_per_epoch": per_epoch,
        "qarc_visual_values_per_trace": qarc_total,
        "qarc_vqpn_forward_passes": epochs,
        "qarc_vqrl_actor_passes": epochs,
        "cmdp_state_values_per_trace": cmdp_total,
        "cmdp_candidate_evaluations_per_trace": candidates,
        "visual_to_state_input_count_ratio": qarc_total / cmdp_total,
        "qarc_training_hours_8_agents": values["vqpn_training_time"] + values["vqrl_training_time_8_agents"],
        "qarc_training_hours_20_agents_upper_bound": values["vqpn_training_time"] + values["vqrl_training_time_20_agents"],
        "cmdp_neural_policy_training_hours": 0.0,
        "comparison_scope": "algorithmic input counts and published QARC training reports; not processor-normalized runtime",
    }


def save_original_qarc_results() -> dict:
    summary = original_qarc_workload()
    rows = [{"quantity": key, "value": value} for key, value in summary.items()]
    write_csv(RESULT_TABLES / "original_qarc_matched_workload.csv", rows)
    write_json(RESULT_METRICS / "original_qarc_comparison.json", summary)
    return summary


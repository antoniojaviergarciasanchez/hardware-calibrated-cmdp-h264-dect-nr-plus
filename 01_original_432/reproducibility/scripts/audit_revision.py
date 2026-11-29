"""Audit preserved data and calculate exact planning costs, not new experiments."""

import csv
import hashlib
import json
import os
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dect_cmdp.calibration import aggregate_calibration
from dect_cmdp.planning import full_tree_transition_count
from dect_cmdp.schedule import action_catalog


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    out = ROOT / "results" / "revision"
    out.mkdir(parents=True, exist_ok=True)
    config = json.loads((ROOT / "configs/paper_config.json").read_text())
    catalog = action_catalog()
    write_csv(out / "complete_action_catalog.csv", [dict(action_id=i, **a.__dict__)
                                                   for i, a in enumerate(catalog)])
    cost_rows = []
    for horizon in (1, 2, 3):
        transitions = full_tree_transition_count(len(catalog), horizon)
        cost_rows.append(dict(horizon=horizon, catalog_size=len(catalog),
                              complete_sequences=len(catalog)**horizon,
                              shared_prefix_transitions=transitions,
                              transitions_at_13_decisions=13 * transitions,
                              transition_ratio_to_one_step=transitions / len(catalog),
                              measured_target_runtime_ms="not_measured",
                              new_video_performance="not_evaluated"))
    write_csv(out / "planning_horizon_counts.csv", cost_rows)

    fixed = [
        ("a0", 200, 10, 3, 10, "idr_gated", "reported_hardware_aggregates", "reference"),
        ("aRminus", 150, 10, 3, 10, "idr_gated", "not_measured", "bitrate only"),
        ("aRplus", 250, 10, 3, 10, "idr_gated", "not_measured", "bitrate only"),
        ("aF", 200, 8, 3, 10, "idr_gated", "not_measured", "frame rate only"),
        ("aG", 200, 10, 6, 10, "idr_gated", "not_measured", "IDR period only"),
        ("aA", 200, 10, 3, 6, "idr_gated", "not_measured", "aggregation only"),
        ("aD", 200, 10, 3, 10, "drop_old", "not_measured", "recovery only"),
    ]
    fields = ("action_id", "bitrate_kbps", "frame_rate_fps", "gop_images",
              "aggregation_records", "recovery_mode", "evidence", "purpose")
    write_csv(out / "additional_fixed_action_protocol.csv", [dict(zip(fields, r)) for r in fixed])
    residuals, summary = aggregate_calibration()
    write_csv(out / "preserved_calibration_residuals.csv", residuals)
    report = {
        "revision_date": "2026-10-20",
        "earlier_manuscript": "OJCOMS-07363-2026",
        "catalog_size": len(catalog),
        "calibration": summary,
        "missing_for_full_regeneration": [
            "event-level encoder, H4DX, decoder, and synchronized queue records",
            "numeric class-conditional encoded-size moments",
            "numeric per-window H4DX reliability and service estimates",
            "complete action-conditioned transition and decoded-quality response",
            "numeric reward weights and action-change normalization",
            "numeric cost-budget and decision-runtime measurements",
            "held-out hardware runs at additional fixed actions",
        ],
        "new_hardware_experiments": False,
        "new_video_horizon_performance_evaluations": False,
        "planning_solver_status": "executable generic solver; domain transition must be supplied",
        "source_policy": "retained reported numbers; no fabricated traces or fitted reward weights",
        "environment": {"python": sys.version, "platform": platform.platform(),
                        "machine": platform.machine(), "logical_cpu_count": os.cpu_count()},
    }
    (out / "revision_evidence_audit.json").write_text(json.dumps(report, indent=2) + "\n")
    manifest = []
    for path in sorted((ROOT / "data").rglob("*.csv")):
        manifest.append(dict(path=str(path.relative_to(ROOT)), bytes=path.stat().st_size,
                             sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    write_csv(out / "data_sha256_manifest.csv", manifest)
    print(json.dumps({"catalog_size": len(catalog), "horizon_counts": cost_rows,
                      "calibration": summary}, indent=2))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "pdf.fonttype": 42, "ps.fonttype": 42})
    fig, axes = plt.subplots(1, 2, figsize=(9.3, 3.2), constrained_layout=True)
    x = (1, 2, 3)
    for ax, values, title in (
        (axes[0], [r["shared_prefix_transitions"] for r in cost_rows], "(a) Transitions per decision"),
        (axes[1], [r["transitions_at_13_decisions"] for r in cost_rows], "(b) Transitions over 13 decisions"),
    ):
        ax.bar(x, values, color=("#2463a5", "#d38128", "#477e57"), width=0.6)
        ax.set_yscale("log")
        ax.set_ylim(100, max(values) * 8)
        ax.set_xticks(x, ("H = 1", "H = 2", "H = 3"))
        ax.set_ylabel("Candidate-transition count (log scale)")
        ax.set_title(title, fontsize=11)
        ax.grid(axis="y", alpha=0.22)
        ax.set_axisbelow(True)
        for xi, value in zip(x, values):
            ax.text(xi, value * 1.25, f"{value:,}", ha="center", va="bottom", fontsize=9)
        ax.spines[["top", "right"]].set_visible(False)
    for ext in ("pdf", "png"):
        fig.savefig(out / f"planning_horizon_complexity.{ext}", dpi=190)
    plt.close(fig)


if __name__ == "__main__":
    main()

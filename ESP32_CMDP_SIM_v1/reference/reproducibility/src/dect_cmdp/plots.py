from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

from .io import read_csv
from .paths import (
    FIXED_TRAJECTORIES,
    HARDWARE_AGGREGATES,
    RESULT_FIGURES,
    SCHEDULE_TRACE,
)
from .qarc import original_qarc_workload
from .sensitivity import qarc_inspired_sensitivity


BLUE = "#1f5d99"
ORANGE = "#c45a11"
GREEN = "#2e7d32"
PURPLE = "#6d4aa5"
GRAY = "#606770"


def _configure() -> None:
    plt.rcParams.update(
        {
            "font.family": "DejaVu Sans",
            "font.size": 9,
            "axes.labelsize": 9,
            "axes.titlesize": 10,
            "legend.fontsize": 8,
            "figure.dpi": 150,
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    )


def _save(fig: plt.Figure, stem: str, output_dir: Path = RESULT_FIGURES) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_dir / f"{stem}.png")
    fig.savefig(output_dir / f"{stem}.pdf")
    plt.close(fig)


def plot_fixed_trajectory(scenario: str, figure_number: int) -> None:
    _configure()
    rows = [row for row in read_csv(FIXED_TRAJECTORIES) if row["scenario"] == scenario]
    hardware = next(row for row in read_csv(HARDWARE_AGGREGATES) if row["scenario"] == scenario)
    time = [float(row["time_s"]) for row in rows]
    color = BLUE if scenario == "static" else ORANGE
    specs = [
        ("bitrate_kbps", "Bitrate (kbit/s)", float(hardware["bitrate_kbps"])),
        ("queue_pressure", "Normalized queue pressure", None),
        ("latency_ms", "Latency (ms)", float(hardware["latency_ms"])),
        ("psnr_y_db", "PSNR-Y (dB)", float(hardware["psnr_y_db"])),
    ]
    fig, axes = plt.subplots(2, 2, figsize=(10.8, 6.5), constrained_layout=True)
    for label, (column, ylabel, measured) in zip("abcd", specs):
        ax = axes.flat[ord(label) - ord("a")]
        values = [float(row[column]) for row in rows]
        ax.plot(time, values, color=color, marker="o", linewidth=1.6, markersize=3.8, label="Model trajectory")
        if measured is not None:
            ax.axhline(measured, color="black", linestyle="--", linewidth=1.1, label="Measured mean")
        ax.set_xlabel("Time (s)")
        ax.set_ylabel(ylabel)
        ax.grid(axis="y", color="#d9dde3", linewidth=0.6)
        ax.legend(loc="best")
        ax.text(0.01, 0.98, f"({label})", transform=ax.transAxes, va="top", fontweight="bold")
    fig.suptitle(f"{scenario.capitalize()}-scene fixed-operating-point model trajectory", fontweight="bold")
    _save(fig, f"figure_{figure_number}_{scenario}")


def plot_schedule() -> None:
    _configure()
    rows = read_csv(SCHEDULE_TRACE)
    time = [float(row["time_s"]) for row in rows]
    fig, axes = plt.subplots(2, 2, figsize=(10.8, 6.7), constrained_layout=True)

    axes[0, 0].plot(time, [row["target_bitrate_kbps"] for row in rows], color=ORANGE, marker="s", label="Schedule target $R_t$")
    axes[0, 0].axhline(200, color="black", linestyle="--", label="Fixed target $R_0$")
    axes[0, 0].set_ylabel("Target bitrate (kbit/s)")

    axes[0, 1].plot(time, [row["aggregation_records"] for row in rows], color=GREEN, marker="o", label="Aggregation $A_t$")
    axes[0, 1].plot(time, [row["gop_images"] for row in rows], color=BLUE, marker="^", label="GOP $G_t$")
    axes[0, 1].set_ylabel("Selected value")

    axes[1, 0].plot(time, [row["fixed_latency_ms"] for row in rows], color=GRAY, marker="o", label="Fixed action")
    axes[1, 0].plot(time, [row["schedule_latency_ms"] for row in rows], color=ORANGE, marker="s", label="Schedule")
    axes[1, 0].axhline(481.4, color="black", linestyle="--", label="Measured mean")
    axes[1, 0].axhline(500.0, color="#9f1d20", linestyle=":", label="500-ms limit")
    axes[1, 0].set_ylabel("Latency (ms)")

    axes[1, 1].plot(time, [row["fixed_psnr_y_db"] for row in rows], color=GRAY, marker="o", label="Fixed action")
    axes[1, 1].plot(time, [row["schedule_psnr_y_db"] for row in rows], color=ORANGE, marker="s", label="Schedule")
    axes[1, 1].axhline(32.5, color="black", linestyle="--", label="Measured mean")
    axes[1, 1].set_ylabel("PSNR-Y (dB)")

    titles = ["(a) Target-bitrate decision", "(b) Aggregation and GOP decisions", "(c) Modeled latency", "(d) Modeled PSNR-Y"]
    for ax, title in zip(axes.flat, titles):
        ax.set_title(title)
        ax.set_xlabel("Time (s)")
        ax.grid(axis="y", color="#d9dde3", linewidth=0.6)
        ax.legend(loc="best")
    fig.suptitle("Deterministic constraint-aware schedule in the dynamic scenario", fontweight="bold")
    _save(fig, "figure_6_constraint_aware_schedule")


def plot_qarc_inspired_sensitivity() -> None:
    _configure()
    table, _ = qarc_inspired_sensitivity()
    bitrate = [float(row["mean_bitrate_kbps"]) for row in table]
    fig, axes = plt.subplots(1, 3, figsize=(12.2, 3.6), constrained_layout=True)

    axes[0].plot(bitrate, [row["ro_mean_latency_ms"] for row in table], color=PURPLE, marker="o", label="QARC-inspired rate-only")
    axes[0].plot(bitrate, [row["fa_mean_latency_ms"] for row in table], color=BLUE, marker="s", label="Full-action schedule")
    axes[0].axhline(500, color="#9f1d20", linestyle="--", linewidth=1, label="500-ms limit")
    axes[0].set_ylabel("Mean latency (ms)")

    axes[1].plot(bitrate, [row["ro_mean_psnr_y_db"] for row in table], color=PURPLE, marker="o", label="QARC-inspired rate-only")
    axes[1].plot(bitrate, [row["fa_mean_psnr_y_db"] for row in table], color=BLUE, marker="s", label="Full-action schedule")
    axes[1].set_ylabel("Mean PSNR-Y (dB)")

    axes[2].plot(bitrate, [row["ro_latency_violation_percent"] for row in table], color=PURPLE, marker="o", label="QARC-inspired rate-only")
    axes[2].plot(bitrate, [row["fa_latency_violation_percent"] for row in table], color=BLUE, marker="s", label="Full-action schedule")
    axes[2].set_ylabel("Latency violations (%)")

    for label, ax in zip("abc", axes):
        ax.set_xlabel("Mean encoded-bitrate demand (kbit/s)")
        ax.grid(axis="y", color="#d9dde3", linewidth=0.6)
        ax.set_title(f"({label})")
        ax.legend(loc="best")
    fig.suptitle("Local sensitivity: QARC-inspired rate-only versus full-action schedule", fontweight="bold")
    _save(fig, "qarc_inspired_sensitivity")


def _box(ax, x: float, y: float, width: float, height: float, text: str, color: str) -> None:
    patch = FancyBboxPatch(
        (x, y), width, height, boxstyle="round,pad=0.02,rounding_size=0.02",
        linewidth=1.5, edgecolor=color, facecolor=color + "12"
    )
    ax.add_patch(patch)
    ax.text(x + width / 2, y + height / 2, text, ha="center", va="center", fontsize=8.5)


def _arrow(ax, x1: float, y1: float, x2: float, y2: float, color: str) -> None:
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=12, linewidth=1.4, color=color))


def plot_original_qarc_architecture() -> None:
    _configure()
    fig, ax = plt.subplots(figsize=(12.5, 5.2), constrained_layout=True)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    _box(ax, 0.06, 0.81, 0.88, 0.12, "Matched 180-s profile: 1008 x 576, 10 frame/s, 200 kbit/s, GOP 3, A=10, MCS 4, 13 epochs", GRAY)
    ax.text(0.02, 0.61, "Original\nQARC", color=ORANGE, fontweight="bold", ha="center", va="center")
    qtexts = [
        "25 RGB frames\n64 x 36\n172,800 values/epoch",
        "VQPN\n13 quality-prediction\nforward passes",
        "VQRL actor\n13 policy\nforward passes",
        "Four compatible\nbitrate actions",
    ]
    ctexts = [
        "Nine high-level\nstate components\n117 values/trace",
        "432 closed-form\ncandidates/epoch",
        "Feasibility filter\nlatency, queues,\ndecodability, cost",
        "Deterministic\nargmax action",
    ]
    xs = [0.08, 0.31, 0.54, 0.77]
    for x, text in zip(xs, qtexts):
        _box(ax, x, 0.51, 0.17, 0.19, text, ORANGE)
    for x, text in zip(xs, ctexts):
        _box(ax, x, 0.16, 0.17, 0.19, text, BLUE)
    for left, right in zip(xs[:-1], xs[1:]):
        _arrow(ax, left + 0.17, 0.605, right, 0.605, ORANGE)
        _arrow(ax, left + 0.17, 0.255, right, 0.255, BLUE)
    ax.text(0.02, 0.26, "CMDP", color=BLUE, fontweight="bold", ha="center", va="center")
    ax.text(0.5, 0.03, "Controller-side structures under the matched paper workload", ha="center", fontweight="bold")
    _save(fig, "figure_7_original_qarc_vs_cmdp_structure")


def plot_original_qarc_costs() -> None:
    _configure()
    summary = original_qarc_workload()
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 4.3), constrained_layout=True)
    labels = ["Original QARC\n8 agents", "Original QARC\n20 agents", "CMDP\nschedule"]
    vqpn = [1, 1, 0]
    vqrl = [22, 5, 0]
    axes[0].bar(labels, vqpn, color=BLUE, label="VQPN")
    axes[0].bar(labels, vqrl, bottom=vqpn, color=ORANGE, label="VQRL")
    axes[0].set_ylabel("Reported training time (h)")
    axes[0].set_title("(a) Offline policy construction")
    axes[0].legend()
    axes[0].grid(axis="y", color="#d9dde3", linewidth=0.6)

    xlabels = ["Original\nQARC", "CMDP"]
    values = [summary["qarc_visual_values_per_trace"], summary["cmdp_state_values_per_trace"]]
    axes[1].scatter(xlabels, values, s=100, color=[ORANGE, BLUE])
    axes[1].set_yscale("log")
    axes[1].set_ylabel("Controller input values (180 s)")
    axes[1].set_title("(b) Matched 13-epoch workload")
    axes[1].grid(axis="y", color="#d9dde3", linewidth=0.6)
    for x, value in zip(xlabels, values):
        axes[1].annotate(f"{value:,.0f}", (x, value), xytext=(0, 8), textcoords="offset points", ha="center")
    fig.suptitle("Original QARC and CMDP controller-side cost comparison", fontweight="bold")
    _save(fig, "figure_8_original_qarc_vs_cmdp_costs")


def generate_all_figures() -> None:
    plot_fixed_trajectory("static", 4)
    plot_fixed_trajectory("dynamic", 5)
    plot_schedule()
    plot_qarc_inspired_sensitivity()
    plot_original_qarc_architecture()
    plot_original_qarc_costs()


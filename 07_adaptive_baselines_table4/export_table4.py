"""Export manuscript Table 4 with explicit provenance; never substitute FA_replay."""
import argparse
import csv
from decimal import Decimal, ROUND_HALF_UP
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIELDS = ["perturbation_percent", "strategy", "mean_reference_demand_kbps",
          "mean_normalized_queue_pressure", "mean_latency_ms", "mean_psnr_y_db",
          "latency_violation_percent", "evaluation_units", "aggregation", "source"]
METRICS = FIELDS[2:7]


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def table_rows(results_dir):
    historical = read_csv(results_dir / "historical_table4_reproduced.csv")
    additional = read_csv(results_dir / "summary.csv")
    rows = []
    for delta in (-10, 0, 10):
        old = [r for r in historical if int(r["perturbation_percent"]) == delta]
        assert len(old) == 1
        old = old[0]
        for strategy in ("RO", "FA", "RB", "FR", "QF"):
            row = {"perturbation_percent": str(delta), "strategy": strategy}
            if strategy in ("RO", "FA"):
                prefix = strategy.lower()
                row.update(
                    mean_reference_demand_kbps=old["mean_bitrate_kbps"],
                    mean_normalized_queue_pressure=(old["ro_mean_queue_pressure"] if strategy == "RO" else "NR"),
                    mean_latency_ms=old[f"{prefix}_mean_latency_ms"],
                    mean_psnr_y_db=old[f"{prefix}_mean_psnr_y_db"],
                    latency_violation_percent=old[f"{prefix}_latency_violation_percent"],
                    evaluation_units="13 instants",
                    aggregation="instant-averaged latency/quality; instant violation fraction",
                    source="historical_table4_reproduced.csv",
                )
            else:
                matches = [r for r in additional if r["strategy"] == strategy
                           and int(r["perturbation_percent"]) == delta
                           and r["scene"] == "dynamic" and r["constant_control"] == "False"]
                assert len(matches) == 1, (strategy, delta)
                new = matches[0]
                assert new["no_decoding_windows"] == "0"
                row.update(
                    mean_reference_demand_kbps=new["mean_input_demand_kbps"],
                    mean_normalized_queue_pressure=new["window_mean_end_queue_pressure"],
                    mean_latency_ms=new["frame_weighted_latency_ms"],
                    mean_psnr_y_db=new["frame_weighted_psnr_y_db"],
                    latency_violation_percent=new["window_latency_violation_percent"],
                    evaluation_units="12 windows",
                    aggregation="frame-weighted latency/quality; endpoint queue mean; window violation fraction",
                    source="summary.csv",
                )
            rows.append(row)
    assert len(rows) == 15
    return rows


def csv_text(rows, one_decimal=False):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    for original in rows:
        row = dict(original)
        if one_decimal:
            for key in METRICS:
                if row[key] != "NR":
                    row[key] = str(Decimal(row[key]).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
        writer.writerow(row)
    return stream.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-dir", type=Path, default=ROOT / "results")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "manuscript_table4")
    parser.add_argument("--check", action="store_true", help="Check exports without writing files.")
    args = parser.parse_args()
    rows = table_rows(args.results_dir)
    for name, rounded in [("table4_full_precision.csv", False), ("table4_one_decimal.csv", True)]:
        expected = csv_text(rows, rounded)
        target = args.output_dir / name
        if args.check:
            assert target.read_text(encoding="utf-8") == expected, target
        else:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            target.write_text(expected, encoding="utf-8")
    print("PASS: 15 rows, five strategies, three perturbations; historical FA preserved.")


if __name__ == "__main__":
    main()

import unittest

from dect_cmdp.calibration import aggregate_calibration
from dect_cmdp.qarc import original_qarc_workload
from dect_cmdp.schedule import action_catalog, reported_schedule_metrics, validate_reported_actions
from dect_cmdp.sensitivity import qarc_inspired_sensitivity


class PaperResultRegressionTests(unittest.TestCase):
    def test_calibration_residual(self):
        _, summary = aggregate_calibration()
        self.assertAlmostEqual(summary["max_absolute_residual_percent"], 2.839879154078543, places=9)
        self.assertEqual(summary["max_residual_scenario"], "static")
        self.assertEqual(summary["max_residual_metric"], "bitrate_kbps")

    def test_action_catalog_and_schedule(self):
        self.assertEqual(len(action_catalog()), 432)
        rows, summary = reported_schedule_metrics()
        validate_reported_actions(rows)
        self.assertEqual(summary["candidate_evaluations"], 5616)
        self.assertAlmostEqual(summary["schedule_mean_latency_ms"], 454.0)
        self.assertAlmostEqual(summary["schedule_mean_psnr_y_db"], 33.323076923076925)
        self.assertAlmostEqual(summary["schedule_latency_violation_percent"], 0.0)

    def test_qarc_inspired_sensitivity(self):
        table, summary = qarc_inspired_sensitivity()
        self.assertAlmostEqual(summary["ro_latency_slope_ms_per_kbps"], 1.348174532502224, places=12)
        self.assertAlmostEqual(summary["fa_latency_slope_ms_per_kbps"], 0.5146927871772013, places=12)
        self.assertAlmostEqual(summary["latency_sensitivity_reduction_percent"], 61.822985468956404, places=9)
        self.assertAlmostEqual(summary["ro_latency_r_squared"], 0.94513877644555, places=12)
        self.assertAlmostEqual(summary["fa_latency_r_squared"], 0.8309844441017429, places=12)
        self.assertAlmostEqual(table[1]["ro_latency_violation_percent"], 100 * 5 / 13)
        self.assertAlmostEqual(table[2]["ro_latency_violation_percent"], 100 * 12 / 13)
        self.assertAlmostEqual(table[2]["fa_latency_violation_percent"], 0.0)

    def test_original_qarc_matched_workload(self):
        summary = original_qarc_workload()
        self.assertEqual(summary["qarc_visual_values_per_epoch"], 172800)
        self.assertEqual(summary["qarc_visual_values_per_trace"], 2246400)
        self.assertEqual(summary["cmdp_state_values_per_trace"], 117)
        self.assertEqual(summary["cmdp_candidate_evaluations_per_trace"], 5616)
        self.assertEqual(summary["visual_to_state_input_count_ratio"], 19200)


if __name__ == "__main__":
    unittest.main()

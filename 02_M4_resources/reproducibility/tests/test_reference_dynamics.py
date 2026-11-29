import copy
from dataclasses import asdict, replace
import json
from pathlib import Path
import unittest

from dect_cmdp.io import load_json, read_csv
from dect_cmdp.model import Action
from dect_cmdp.reference_dynamics import (
    ChainState, baseline_action, identify_aggregate_parameters, select_action, transition,
)
from dect_cmdp.reference_reward import action_change, reward_components
from dect_cmdp.schedule import action_catalog

ROOT = Path(__file__).resolve().parents[1]


class ReferenceDynamicsTests(unittest.TestCase):
    def setUp(self):
        self.paper = load_json(ROOT / 'configs/paper_config.json')
        self.design = load_json(ROOT / 'configs/documented_reference_v2.json')
        self.scenes = identify_aggregate_parameters(read_csv(ROOT / 'data/hardware/aggregate_measurements.csv'), self.paper)
        self.scene = self.scenes[0]
        self.a0 = baseline_action(self.paper)
        self.actions = action_catalog(ROOT / 'configs/paper_config.json')

    def step(self, state=None, action=None, duration=1.0, **kwargs):
        return transition(state or ChainState(), action or self.a0, self.scene,
                          self.paper, self.design, duration, **kwargs)

    def test_identified_combinations(self):
        static = next(s for s in self.scenes if s.name == 'static')
        dynamic = next(s for s in self.scenes if s.name == 'dynamic')
        self.assertAlmostEqual(static.available_image_fraction, 0.82)
        self.assertAlmostEqual(dynamic.available_image_fraction, 0.81)
        self.assertAlmostEqual(static.decoded_image_mean_bytes, 165500 / (8 * 8.2))
        self.assertAlmostEqual(dynamic.decoded_image_mean_bytes, 261500 / (8 * 8.1))

    def test_all_432_actions_have_finite_bounded_transitions(self):
        for action in self.actions:
            with self.subTest(action=action):
                state, output = self.step(action=action)
                self.assertEqual(state.time_s, 1.0)
                self.assertGreaterEqual(output['queue_pressure'], 0)
                self.assertLessEqual(output['queue_pressure'], 1)
                self.assertGreaterEqual(output['decodable_fraction'], 0)
                self.assertLessEqual(output['decodable_fraction'], 1)
                json.dumps(output, allow_nan=False)
                self.assert_conservation(0, output)

    def assert_conservation(self, initial_pending, outcome):
        self.assertEqual(initial_pending + outcome['generated_images'],
                         outcome['decoded_images'] + outcome['invalid_forwarded']
                         + sum(outcome['drops'].values()) + outcome['pending_images'])

    def test_pure_and_repeatable(self):
        original = ChainState()
        snapshot = asdict(original)
        a = self.step(original)
        b = self.step(original)
        self.assertEqual(a, b)
        self.assertEqual(asdict(original), snapshot)

    def test_continuous_and_split_propagation_match(self):
        full, all_output = self.step(duration=10)
        half, first = self.step(duration=5)
        split, second = self.step(half, duration=5)
        self.assertEqual(full.generated_count, split.generated_count)
        self.assertEqual(full.next_tick, split.next_tick)
        self.assertEqual(full.source, split.source)
        self.assertEqual(full.radio, split.radio)
        self.assertEqual(full.uart, split.uart)
        self.assertEqual(all_output['decoded_images'], first['decoded_images'] + second['decoded_images'])

    def test_queue_overflow_is_counted(self):
        self.paper['queues']['h264d_records'] = 2
        _, output = self.step()
        self.assertGreater(output['drops'].get('source_overflow', 0), 0)
        self.assert_conservation(0, output)

    def test_uart_overflow_is_counted(self):
        self.paper['queues']['uart_bytes'] = 1
        _, output = self.step(duration=2)
        self.assertGreater(output['drops'].get('uart_overflow', 0), 0)
        self.assert_conservation(0, output)

    def test_queued_work_keeps_original_aggregation(self):
        self.design['closure_assumptions']['offered_h4dx_service_bps'] = 2000
        state, _ = self.step(duration=1)
        old_ids = {job.image_id for job in state.radio}
        other = replace(self.a0, aggregation_records=4)
        later, output = self.step(state, other, duration=0.1)
        self.assertTrue(old_ids)
        self.assertTrue(all(job.aggregation == 10 for job in later.radio if job.image_id in old_ids))
        self.assert_conservation(sum(len(q) for q in (state.source, state.radio, state.uart)), output)

    def test_missing_idr_cannot_restore_decoder(self):
        self.design['closure_assumptions']['h4dx_delivery_ratio'] = 0.0
        state, output = self.step(duration=2)
        self.assertEqual(output['decoded_images'], 0)
        self.assertFalse(state.decoder_synchronized)
        self.assertGreater(output['drops'].get('incomplete', 0), 0)

    def test_missing_parameter_sets_prevent_decoding(self):
        self.design['closure_assumptions']['parameter_sets_present'] = False
        state, output = self.step(duration=2)
        self.assertEqual(output['decoded_images'], 0)
        self.assertFalse(state.decoder_synchronized)
        self.assertEqual(output['invalid_forwarded'], 0)

    def test_complete_idr_restores_recovery_after_loss(self):
        self.design['closure_assumptions']['h4dx_delivery_ratio'] = 0.0
        lost, _ = self.step(duration=1)
        self.assertFalse(lost.decoder_synchronized)
        self.design['closure_assumptions']['h4dx_delivery_ratio'] = 1.0
        restored, output = self.step(lost, duration=1)
        self.assertTrue(restored.decoder_synchronized)
        self.assertGreater(output['decoded_images'], 0)
        self.assertEqual(output['invalid_forwarded'], 0)

    def test_radio_overflow_is_counted(self):
        self.paper['queues']['h4dx_units'] = 1
        _, output = self.step(duration=2)
        self.assertGreater(output['drops'].get('radio_overflow', 0), 0)
        self.assert_conservation(0, output)

    def test_loss_realization_is_repeatable(self):
        self.design['closure_assumptions']['h4dx_delivery_ratio'] = 0.99
        self.assertEqual(self.step(duration=4), self.step(duration=4))

    def test_zero_loss_idr_gate_forwards_only_decodable_images(self):
        state, output = self.step(duration=5)
        self.assertTrue(state.decoder_synchronized)
        self.assertGreater(output['decoded_images'], 0)
        self.assertEqual(output['invalid_forwarded'], 0)

    def test_action_change_endpoints(self):
        a = Action(150, 6, 3, 4, 'retain')
        b = Action(300, 10, 10, 10, 'idr_gated')
        self.assertEqual(action_change(a, a, self.paper, self.design), 0)
        self.assertAlmostEqual(action_change(a, b, self.paper, self.design), 1)
        self.assertAlmostEqual(action_change(a, replace(a, recovery_mode='drop_old'), self.paper, self.design), 0.2)

    def test_change_is_bounded_symmetric_over_catalog(self):
        for action in self.actions:
            delta = action_change(self.a0, action, self.paper, self.design)
            self.assertGreaterEqual(delta, 0)
            self.assertLessEqual(delta, 1)
            self.assertEqual(delta, action_change(action, self.a0, self.paper, self.design))

    def test_numerical_reward_terms(self):
        output = {'decoded_images': 1, 'psnr_y_db': 40, 'latency_ms': 500,
                  'video_age_ms': 500, 'decodable_fraction': 1}
        terms = reward_components(output, 0, self.design)
        self.assertAlmostEqual(terms['total'], 0.6)
        self.assertEqual(terms['quality'], 1)

    def test_reward_preferences_are_monotone(self):
        output = {'decoded_images': 1, 'psnr_y_db': 40, 'latency_ms': 100,
                  'video_age_ms': 100, 'decodable_fraction': 1}
        base = reward_components(output, 0, self.design)['total']
        for key, value in (('latency_ms', 200), ('video_age_ms', 200), ('decodable_fraction', 0.9), ('psnr_y_db', 39)):
            changed = dict(output, **{key: value})
            self.assertLess(reward_components(changed, 0, self.design)['total'], base)
        self.assertLess(reward_components(output, 1, self.design)['total'], base)

    def test_selector_calls_real_transition_for_every_candidate(self):
        selected, meta, rows = select_action(ChainState(), self.a0, self.actions, self.scene,
                                            self.paper, self.design, 1.0)
        self.assertIn(selected, self.actions)
        self.assertEqual(meta['evaluated'], 432)
        self.assertEqual(len(rows), 432)
        self.assertTrue(all('reward_quality' in row for row in rows))

    def test_empty_feasible_set_is_explicit(self):
        self.paper['constraints']['latency_max_ms'] = 0
        _, metadata, _ = select_action(ChainState(), self.a0, self.actions, self.scene,
                                      self.paper, self.design, 1.0)
        self.assertTrue(metadata['fallback_used'])
        self.assertEqual(metadata['feasible_count'], 0)

    def test_design_and_paper_inputs_not_mutated(self):
        before = copy.deepcopy((self.paper, self.design))
        self.step(duration=2)
        self.assertEqual(before, (self.paper, self.design))

    def test_invalid_action_rejected(self):
        with self.assertRaises(ValueError):
            self.step(action=replace(self.a0, aggregation_records=11))


if __name__ == '__main__':
    unittest.main()

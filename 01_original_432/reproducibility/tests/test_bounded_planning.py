import unittest
from dect_cmdp.bounded_planning import beam_transition_bound, plan_beam


class BoundedPlanningTests(unittest.TestCase):
    def plan(self, h, width=8, budget=100, feasible=lambda row: True):
        return plan_beam(0, 0, (0, 1), lambda s, a: (s + a, {'state': s, 'action': a}),
                         lambda prev, a, row: (5 if row['state'] else 0) + a,
                         feasible, 0.95, h, width, budget,
                         lambda prev, a, row: (a,))

    def test_counts(self):
        self.assertEqual([beam_transition_bound(432, h, 8) for h in (1, 2, 3)],
                         [432, 3888, 7344])

    def test_one_step(self):
        result = self.plan(1)
        self.assertEqual(result.action, 1)
        self.assertEqual(result.transition_evaluations, 2)

    def test_unpruned_small_tree(self):
        self.assertEqual(self.plan(3).transition_evaluations, 14)

    def test_budget(self):
        with self.assertRaises(ValueError):
            self.plan(3, budget=3)

    def test_empty_feasible_set(self):
        result = self.plan(3, feasible=lambda row: False)
        self.assertIsNone(result.action)
        self.assertEqual(result.path, ())
        self.assertEqual(result.transition_evaluations, 2)

    def test_repeatability(self):
        self.assertEqual(self.plan(3, width=2), self.plan(3, width=2))

    def test_feasible_pruning(self):
        result = self.plan(3, feasible=lambda row: row['action'] == 0)
        self.assertEqual(result.path, (0, 0, 0))
        self.assertEqual(result.transition_evaluations, 6)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            beam_transition_bound(0, 1, 8)

    def test_domain_one_step_matches_reference_selector(self):
        from pathlib import Path
        from dect_cmdp.io import load_json, read_csv
        from dect_cmdp.reference_dynamics import (
            ChainState, baseline_action, identify_aggregate_parameters,
            transition, select_action, feasible,
        )
        from dect_cmdp.reference_reward import action_change, reward_components
        from dect_cmdp.schedule import action_catalog
        root = Path(__file__).resolve().parents[1]
        paper = load_json(root / 'configs/paper_config.json')
        design = load_json(root / 'results/documented_reference_v2/resolved_design.json')
        scene = identify_aggregate_parameters(read_csv(root / 'data/hardware/aggregate_measurements.csv'), paper)[0]
        a0, state = baseline_action(paper), ChainState()
        actions = tuple(action_catalog(root / 'configs/paper_config.json'))
        expected, _, _ = select_action(state, a0, list(actions), scene, paper, design, 5)
        result = plan_beam(state, a0, actions,
                           lambda s, a: transition(s, a, scene, paper, design, 5,
                                                   design['execution']['planning_loss_seed']),
                           lambda prev, a, row: reward_components(row, action_change(prev, a, paper, design), design)['total'],
                           lambda row: feasible(row, paper), design['reward']['discount'], 1, 8, 7344,
                           lambda prev, a, row: (row['queue_pressure'], row['video_age_ms'], action_change(prev, a, paper, design)))
        self.assertEqual(result.action, expected)
        self.assertEqual(result.transition_evaluations, 432)


if __name__ == '__main__':
    unittest.main()

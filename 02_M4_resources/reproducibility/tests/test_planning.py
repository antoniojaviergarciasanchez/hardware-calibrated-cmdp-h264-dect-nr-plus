import unittest

from dect_cmdp.model import Action
from dect_cmdp.planning import full_tree_transition_count, plan_exact


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.a = Action(150, 10, 3, 10, "idr_gated")
        self.b = Action(200, 10, 3, 10, "idr_gated")

    def test_shared_prefix_counts(self):
        self.assertEqual(full_tree_transition_count(432, 1), 432)
        self.assertEqual(full_tree_transition_count(432, 2), 187056)
        self.assertEqual(full_tree_transition_count(432, 3), 80808624)

    def test_one_step_matches_greedy(self):
        result = plan_exact(0, (self.a, self.b), (None,),
                            lambda s, a, f: (s, {"r": a.bitrate_kbps}),
                            lambda s, a, o: o["r"], lambda s, a, o: True,
                            gamma=0.9, horizon=1)
        self.assertEqual(result.action, self.b)
        self.assertEqual(result.transition_evaluations, 2)

    def test_horizon_changes_choice_on_toy_problem(self):
        # Deliberately synthetic two-action system testing look-ahead logic.
        def transition(state, action, forecast):
            if state == "start":
                return ("good" if action == self.a else "bad"), {"r": 0 if action == self.a else 1}
            return state, {"r": 10 if state == "good" else -10}
        common = dict(initial_state="start", actions=(self.a, self.b),
                      forecasts=(None, None, None), transition=transition,
                      reward=lambda s, a, o: o["r"], feasible=lambda s, a, o: True,
                      gamma=0.9)
        self.assertEqual(plan_exact(**common, horizon=1).action, self.b)
        self.assertEqual(plan_exact(**common, horizon=2).action, self.a)
        self.assertEqual(plan_exact(**common, horizon=3).transition_evaluations, 14)

    def test_prunes_infeasible_branch(self):
        result = plan_exact(0, (self.a, self.b), (None, None),
                            lambda s, a, f: (s, {}), lambda s, a, o: 0,
                            lambda s, a, o: a == self.a, gamma=0.9, horizon=2)
        self.assertEqual(result.transition_evaluations, 4)
        self.assertEqual(result.feasible_complete_sequences, 1)

    def test_empty_feasible_set_is_not_safe_claim(self):
        result = plan_exact(0, (self.a,), (None,), lambda s, a, f: (s, {}),
                            lambda s, a, o: 0, lambda s, a, o: False,
                            gamma=0.9, horizon=1)
        self.assertIsNone(result.action)
        self.assertIsNone(result.discounted_reward)

    def test_invalid_discount(self):
        with self.assertRaises(ValueError):
            plan_exact(0, (self.a,), (None,), lambda s, a, f: (s, {}),
                       lambda s, a, o: 0, lambda s, a, o: True,
                       gamma=1.0, horizon=1)


if __name__ == "__main__":
    unittest.main()

"""Exact deterministic finite-horizon search with caller-supplied dynamics.

This solver does not identify missing encoder or radio response parameters.
Tests use mathematical toy systems, never purported DECT hardware data.
"""

from dataclasses import dataclass
from math import isfinite
from typing import Any, Callable, Iterable

from .model import Action


@dataclass(frozen=True)
class PlanningResult:
    action: Action | None
    discounted_reward: float | None
    predicted_actions: tuple[Action, ...]
    transition_evaluations: int
    feasible_complete_sequences: int


def full_tree_transition_count(catalog_size: int, horizon: int) -> int:
    """Count shared-prefix transitions before feasibility pruning."""
    if catalog_size < 1 or horizon < 1:
        raise ValueError("catalog_size and horizon must be positive")
    return sum(catalog_size**depth for depth in range(1, horizon + 1))


def plan_exact(
    initial_state: Any,
    actions: Iterable[Action],
    forecasts: tuple[Any, ...],
    transition: Callable[[Any, Action, Any], tuple[Any, dict]],
    reward: Callable[[Any, Action, dict], float],
    feasible: Callable[[Any, Action, dict], bool],
    gamma: float,
    horizon: int,
    tie_key: Callable[[tuple[Action, ...], tuple[dict, ...]], tuple] | None = None,
) -> PlanningResult:
    """Search every feasible sequence and apply its first action.

    ``transition`` must be pure: it must return a new state without mutating
    the input. ``forecasts`` must be constructed from information available
    at decision time, unless the experiment is explicitly marked as oracle.
    Empty feasible sets are returned explicitly; no unverified safe fallback
    is silently substituted. CPU runtimes and hardware feasibility are not
    inferred from transition counts.
    """
    catalog = tuple(actions)
    if not catalog or horizon < 1 or len(forecasts) < horizon:
        raise ValueError("nonempty catalog and one forecast per step required")
    if not 0 <= gamma < 1:
        raise ValueError("gamma must lie in [0, 1)")
    best_score = None
    best_key = None
    best_path: tuple[Action, ...] = ()
    evaluated = 0
    leaves = 0
    path: list[Action] = []
    outcomes: list[dict] = []

    def visit(state, depth, score):
        nonlocal evaluated, leaves, best_score, best_key, best_path
        if depth == horizon:
            leaves += 1
            key = tie_key(tuple(path), tuple(outcomes)) if tie_key else ()
            if best_score is None or score > best_score or (score == best_score and key < best_key):
                best_score, best_key, best_path = score, key, tuple(path)
            return
        for action in catalog:
            next_state, outcome = transition(state, action, forecasts[depth])
            evaluated += 1
            if not feasible(next_state, action, outcome):
                continue
            step_reward = float(reward(state, action, outcome))
            if not isfinite(step_reward):
                raise ValueError("reward must be finite")
            path.append(action)
            outcomes.append(outcome)
            visit(next_state, depth + 1, score + gamma**depth * step_reward)
            outcomes.pop()
            path.pop()

    visit(initial_state, 0, 0.0)
    return PlanningResult(best_path[0] if best_path else None, best_score,
                          best_path, evaluated, leaves)

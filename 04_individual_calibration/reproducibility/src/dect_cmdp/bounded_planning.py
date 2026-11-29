"""Deterministic beam-limited planning, not exhaustive CMDP optimization."""

from dataclasses import dataclass
from math import isfinite
from typing import Any, Callable


@dataclass(frozen=True)
class BeamResult:
    action: Any
    path: tuple
    discounted_reward: float | None
    transition_evaluations: int
    retained_sequences: int


def beam_transition_bound(catalog_size: int, horizon: int, width: int) -> int:
    if min(catalog_size, horizon, width) < 1:
        raise ValueError('positive catalog size, horizon, and beam width required')
    parents, total = 1, 0
    for _ in range(horizon):
        total += parents * catalog_size
        parents = min(width, parents * catalog_size)
    return total


def plan_beam(initial_state: Any, previous: Any, actions: tuple,
              transition: Callable, reward: Callable, feasible: Callable,
              gamma: float, horizon: int, width: int, budget: int,
              outcome_tie: Callable) -> BeamResult:
    """Expand every action from retained prefixes, then keep the best ``width``.

    Callbacks receive only the supplied model state and action. The caller is
    responsible for a causal forecast and for applying just the first action.
    Exact one-step argmax is recovered at H=1. Longer horizons are approximate.
    """
    if not actions or not 0 <= gamma < 1:
        raise ValueError('nonempty action catalog and discount in [0,1) required')
    if beam_transition_bound(len(actions), horizon, width) > budget:
        raise ValueError('planning horizon exceeds the common enumeration budget')
    # State, previous action, action path, score, path tie fields, catalog IDs.
    beam = [(initial_state, previous, (), 0.0, (), ())]
    evaluated = 0
    for depth in range(horizon):
        children = []
        for state, last, path, score, ties, indices in beam:
            for index, action in enumerate(actions):
                next_state, outcome = transition(state, action)
                evaluated += 1
                if not feasible(outcome):
                    continue
                value = float(reward(last, action, outcome))
                if not isfinite(value):
                    raise ValueError('nonfinite immediate reward')
                fields = tuple(outcome_tie(last, action, outcome))
                child = (next_state, action, path + (action,),
                         score + gamma**depth * value,
                         ties + (fields,), indices + (index,))
                children.append(child)
        if not children:
            return BeamResult(None, (), None, evaluated, 0)
        # Lexicographic prefix ties preserve the one-step tie convention.
        children.sort(key=lambda node: (-node[3], node[4], node[5]))
        beam = children[:width]
    best = beam[0]
    return BeamResult(best[2][0], best[2], best[3], evaluated, len(beam))

"""Numerically specified preferences for the NEW reference experiment."""

from math import isfinite

from .model import Action


def action_change(previous: Action, current: Action, paper: dict, design: dict) -> float:
    """Weighted range-normalized numeric and Hamming categorical distance."""
    keys = ('bitrate_kbps', 'frame_rate_fps', 'gop_images', 'aggregation_records')
    attrs = ('bitrate_kbps', 'frame_rate_fps', 'gop_images', 'aggregation_records')
    weights = design['action_change']['component_weights']
    if len(weights) != 5 or any(not isfinite(w) or w < 0 for w in weights) or abs(sum(weights) - 1) > 1e-12:
        raise ValueError('five nonnegative change weights summing to one required')
    components = []
    for key, attr in zip(keys, attrs):
        levels = paper['action_space'][key]
        low, high = min(levels), max(levels)
        before, after = getattr(previous, attr), getattr(current, attr)
        if before not in levels or after not in levels:
            raise ValueError('action component outside configured catalog')
        components.append(abs(after - before) / (high - low) if high > low else 0.0)
    modes = paper['action_space']['recovery_mode']
    if previous.recovery_mode not in modes or current.recovery_mode not in modes:
        raise ValueError('unknown recovery mode')
    components.append(float(previous.recovery_mode != current.recovery_mode))
    return sum(w * value for w, value in zip(weights, components))


def reward_components(outcome: dict, change: float, design: dict) -> dict:
    if not isfinite(change) or not 0 <= change <= 1:
        raise ValueError('action-change distance must lie in [0,1]')
    weights = design['reward']['weights']
    norms = design['reward']['normalizers']
    if any(not isfinite(w) or w < 0 for w in weights.values()):
        raise ValueError('reward weights must be finite and nonnegative')
    if any(not isfinite(n) or n <= 0 for n in norms.values()):
        raise ValueError('reward normalizers must be finite and positive')
    quality = outcome['psnr_y_db'] if outcome['decoded_images'] else 0.0
    terms = {
        'quality': weights['quality'] * quality / norms['quality_db'],
        'latency': -weights['latency'] * outcome['latency_ms'] / norms['latency_ms'],
        'age': -weights['age'] * outcome['video_age_ms'] / norms['age_ms'],
        'undecodable': -weights['undecodable'] * (1 - outcome['decodable_fraction']),
        'change': -weights['change'] * change,
    }
    terms['total'] = sum(terms.values())
    if not all(isfinite(value) for value in terms.values()):
        raise ValueError('nonfinite reward term')
    return terms

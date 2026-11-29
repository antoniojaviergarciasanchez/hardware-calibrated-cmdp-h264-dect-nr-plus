"""Matched model-only horizon and fixed-action experiments for Reviewer 2."""

import argparse
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from dect_cmdp.bounded_planning import beam_transition_bound, plan_beam
from dect_cmdp.io import load_json, read_csv, write_csv, write_json
from dect_cmdp.reference_dynamics import (
    ChainState, baseline_action, feasible, identify_aggregate_parameters, transition,
)
from dect_cmdp.reference_reward import action_change, reward_components
from dect_cmdp.schedule import action_catalog
from run_documented_reference import aggregate


def fixed_references(a0):
    return {
        'a0': a0,
        'R150': replace(a0, bitrate_kbps=150),
        'R250': replace(a0, bitrate_kbps=250),
        'F8': replace(a0, frame_rate_fps=8),
        'G6': replace(a0, gop_images=6),
        'A6': replace(a0, aggregation_records=6),
        'drop_old': replace(a0, recovery_mode='drop_old'),
    }


def run(args):
    paper = load_json(ROOT / 'configs/paper_config.json')
    design = load_json(ROOT / 'results/documented_reference_v2/resolved_design.json')
    scenes = identify_aggregate_parameters(read_csv(ROOT / 'data/hardware/aggregate_measurements.csv'), paper)
    actions = tuple(action_catalog(ROOT / 'configs/paper_config.json'))
    a0 = baseline_action(paper)
    windows = paper['evaluation']['epochs_per_scenario'] - 1
    budget = beam_transition_bound(len(actions), 3, args.width)
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    raw, summaries, decisions = [], [], []
    gamma = design['reward']['discount']
    for scene in scenes:
        dt = scene.duration_s / windows
        strategies = [(name, 0, action) for name, action in fixed_references(a0).items()]
        strategies += [(f'H{h}', h, None) for h in args.horizons]
        for name, horizon, fixed in strategies:
            print(f'{scene.name} / {name} / beam width {args.width}', flush=True)
            state, previous, outcomes = ChainState(), a0, []
            elapsed, evaluations, failures, applied = [], 0, 0, []
            for window in range(windows):
                count, path_length = 0, 0
                search_score = None
                if fixed is None:
                    steps = min(horizon, windows - window)
                    cost_fraction = beam_transition_bound(len(actions), steps, args.width) / budget

                    def predict(s, a):
                        nxt, result = transition(s, a, scene, paper, design, dt,
                                                 design['execution']['planning_loss_seed'])
                        result['cpu_cost'] = cost_fraction
                        return nxt, result

                    def score(last, action, result):
                        return reward_components(result, action_change(last, action, paper, design), design)['total']

                    def tie(last, action, result):
                        return (result['queue_pressure'], result['video_age_ms'],
                                action_change(last, action, paper, design))

                    start = perf_counter()
                    plan = plan_beam(state, previous, actions, predict, score,
                                     lambda row: feasible(row, paper), gamma,
                                     steps, args.width, budget, tie)
                    elapsed.append((perf_counter() - start) * 1000)
                    count, path_length = plan.transition_evaluations, len(plan.path)
                    search_score = plan.discounted_reward
                    selected = plan.action
                    failure = selected is None
                    if failure:
                        selected = replace(a0, bitrate_kbps=150, frame_rate_fps=6,
                                           gop_images=3, aggregation_records=4)
                    failures += failure
                    evaluations += count
                else:
                    selected, failure = fixed, False
                nxt, result = transition(state, selected, scene, paper, design, dt)
                result['cpu_cost'] = count / budget
                delta = action_change(previous, selected, paper, design)
                value = reward_components(result, delta, design)['total']
                outcomes.append(result)
                row = {'scenario': scene.name, 'strategy': name, 'beam_width': args.width,
                       'window': window + 1, 'start_s': state.time_s, 'end_s': nxt.time_s,
                       **asdict(selected), 'feasible': feasible(result, paper),
                       'fallback_used': failure, 'action_change': delta, 'reward': value,
                       **{k: v for k, v in result.items() if k != 'drops'},
                       'drops_json': json.dumps(result['drops'], sort_keys=True)}
                raw.append(row)
                applied.append(tuple(asdict(selected).values()))
                if fixed is None:
                    decisions.append({'scenario': scene.name, 'strategy': name,
                                      'beam_width': args.width, 'window': window + 1,
                                      'planned_depth': path_length, 'requested_depth': steps,
                                      'candidate_evaluations': count, 'budget': budget,
                                      'local_decision_ms': elapsed[-1],
                                      'predicted_discounted_reward': search_score,
                                      'fallback_used': failure})
                state, previous = nxt, selected
                if horizon and (window + 1) % 3 == 0:
                    print(f'  completed window {window + 1}/{windows}', flush=True)
            summary = aggregate(outcomes)
            summary.update(scenario=scene.name, strategy=name, beam_width=args.width,
                           candidate_evaluations=evaluations, fallback_decisions=failures,
                           feasible_windows=sum(feasible(x, paper) for x in outcomes),
                           window_count=windows,
                           dropped_images=sum(sum(x['drops'].values()) for x in outcomes),
                           pending_images_at_end=sum(len(q) for q in (state.source, state.radio, state.uart)),
                           mean_reward=statistics.mean(x['reward'] for x in raw[-windows:]),
                           local_median_decision_ms=statistics.median(elapsed) if elapsed else 0,
                           local_p95_decision_ms=statistics.quantiles(elapsed, n=100, method='inclusive')[94] if elapsed else 0,
                           local_max_decision_ms=max(elapsed, default=0),
                           applied_action_digest=sha256(repr(applied).encode()).hexdigest(),
                           evidence='model prediction; local timing is not drone timing')
            summaries.append(summary)
            print(f'  {summary["decoded_fps"]:.4f} fps; {summary["latency_ms"]:.4f} ms; '
                  f'{summary["psnr_y_db"]:.4f} dB proxy; {evaluations} evaluations', flush=True)
            write_csv(output / 'summary.csv', summaries)
            write_csv(output / 'trajectories.csv', raw)
            if decisions:
                write_csv(output / 'decisions.csv', decisions)
    inputs = [ROOT / 'configs/paper_config.json',
              ROOT / 'results/documented_reference_v2/resolved_design.json',
              ROOT / 'data/hardware/aggregate_measurements.csv',
              ROOT / 'src/dect_cmdp/reference_dynamics.py',
              ROOT / 'src/dect_cmdp/reference_reward.py',
              ROOT / 'src/dect_cmdp/bounded_planning.py', Path(__file__)]
    cpu = subprocess.run(['/usr/sbin/sysctl', '-n', 'machdep.cpu.brand_string'],
                         capture_output=True, text=True, check=False).stdout.strip()
    write_json(output / 'protocol_and_manifest.json', {
        'python': sys.version, 'platform': platform.platform(), 'cpu': cpu,
        'beam_width': args.width, 'common_candidate_budget': budget,
        'horizons': args.horizons, 'discount': gamma,
        'forecast': 'Persistence of the same calibrated scene/service parameters; no future event samples or execution losses are read',
        'horizon_boundary': 'Truncated to the remaining transition windows',
        'scope': 'H=1 is exact immediate-reward selection; H=2/3 are beam-limited, not exhaustive optima',
        'timing': 'One sequential local run; median/p95/max across 12 decisions, not independent timing repetitions or drone measurements',
        'constraints': 'Same 500-ms latency, 0.75 queue and decodability tests; common enlarged enumeration budget, not measured CPU time',
        'hardware_validation': 'Only a0 has hardware aggregates; no off-action prediction error is measured',
        'input_sha256': {str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in inputs},
    })
    print('Outputs:', output, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--width', type=int, default=8)
    parser.add_argument('--horizons', type=int, nargs='+', default=[1, 2, 3])
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'results/reviewer2_comparisons')
    run(parser.parse_args())

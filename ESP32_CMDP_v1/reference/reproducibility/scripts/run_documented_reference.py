"""Run the fully specified NEW reference model without historical output CSVs."""

import argparse
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import platform
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from dect_cmdp.io import load_json, read_csv, write_csv, write_json
from dect_cmdp.reference_dynamics import (
    ChainState, baseline_action, feasible, identify_aggregate_parameters,
    select_action, transition,
)
from dect_cmdp.reference_reward import action_change, reward_components
from dect_cmdp.schedule import action_catalog


def aggregate(outcomes):
    duration = sum(row['duration_s'] for row in outcomes)
    count = sum(row['decoded_images'] for row in outcomes)
    return {
        'duration_s': duration,
        'decoded_images': count,
        'decoded_fps': count / duration,
        'bitrate_kbps': 8 * sum(row['decoded_bytes'] for row in outcomes) / (1000 * duration),
        'psnr_y_db': sum(row['psnr_y_db'] * row['decoded_images'] for row in outcomes) / count if count else 0.0,
        'latency_ms': sum(row['latency_ms'] * row['decoded_images'] for row in outcomes) / count if count else None,
        'peak_queue_pressure': max(row['queue_pressure'] for row in outcomes),
        'invalid_forwarded': sum(row['invalid_forwarded'] for row in outcomes),
        'window_latency_violations': sum(row['latency_ms'] > 500 for row in outcomes),
        'provenance': 'new_reference_model_output_not_hardware',
    }


def run(args):
    output = args.output_dir
    paper = load_json(ROOT / 'configs/paper_config.json')
    design = load_json(args.design)
    hardware = read_csv(ROOT / 'data/hardware/aggregate_measurements.csv')
    scenes = identify_aggregate_parameters(hardware, paper)
    a0, actions = baseline_action(paper), action_catalog(ROOT / 'configs/paper_config.json')
    output.mkdir(parents=True, exist_ok=True)

    # One pooled latency target, not two independent scenario latency observations.
    no_offset = json.loads(json.dumps(design))
    no_offset['execution']['latency_offset_ms'] = 0.0
    service_latencies = []
    for scene in scenes:
        _, result = transition(ChainState(), a0, scene, paper, no_offset, scene.duration_s)
        service_latencies.append(result['latency_ms'])
    targets = {float(row['latency_ms']) for row in hardware}
    if len(targets) != 1:
        raise ValueError('this closure expects one shared pooled latency target')
    pooled_target = targets.pop()
    offset = max(0.0, pooled_target - sum(service_latencies) / len(service_latencies))
    design['execution']['latency_offset_ms'] = offset
    write_json(output / 'resolved_design.json', design)
    write_json(output / 'identified_aggregate_parameters.json', {
        'method': 'Closed-form aggregate moment matching plus one shared nonnegative latency offset',
        'scenarios': [asdict(scene) for scene in scenes],
        'pooled_latency_target_ms': pooled_target,
        'shared_latency_offset_ms': offset,
        'scenario_latency_pooling_weights': [1 / len(scenes)] * len(scenes),
        'pooling_weights_provenance': 'Assumed equal scenario weights; original latency observation counts are unavailable',
        'not_identified': ['IDR/P class means and variances', 'H4DX unit reliability',
                           'saturation service capacity', 'off-nominal encoder response',
                           'separate capture, radio scheduling and decoder delays'],
        'new_reference_experiment': True,
    })
    provenance = []
    for scene in scenes:
        for field, rule in (
            ('available_image_fraction', 'hardware decoded_fps / nominal fps; combined throughput factor, not H4DX reliability'),
            ('decoded_image_mean_bytes', '1000 * hardware bitrate_kbps / (8 * hardware decoded_fps); decoded-image mean only'),
            ('reference_psnr_y_db', 'hardware aggregate PSNR-Y anchor; not a rate-quality response fit'),
        ):
            provenance.append({'scenario': scene.name, 'parameter': field,
                               'value': getattr(scene, field), 'source': rule,
                               'status': 'identified_combination_from_rounded_aggregates'})
    for name, value in design['closure_assumptions'].items():
        if name != 'provenance':
            provenance.append({'scenario': 'both', 'parameter': name, 'value': value,
                               'source': design['closure_assumptions']['provenance'],
                               'status': 'unmeasured_design_assumption'})
    provenance.append({'scenario': 'pooled', 'parameter': 'latency_offset_ms', 'value': offset,
                       'source': '481.4 minus mean baseline service latency, conditional on stated closure assumptions',
                       'status': 'conditional_aggregate_fit_not_delay_component_identification'})
    write_csv(output / 'parameter_provenance.csv', provenance)

    all_rows, all_candidates, summaries = [], [], []
    for scene in scenes:
        interval = scene.duration_s / (paper['evaluation']['epochs_per_scenario'] - 1)
        for strategy in ('fixed', 'full_action') if not args.skip_schedule else ('fixed',):
            print(f'Running {scene.name} / {strategy}', flush=True)
            state, previous, outcomes = ChainState(), a0, []
            evaluations = fallbacks = 0
            started = perf_counter()
            for index in range(paper['evaluation']['epochs_per_scenario'] - 1):
                if strategy == 'full_action':
                    selected, search, candidates = select_action(state, previous, actions, scene, paper, design, interval)
                    evaluations += search['evaluated']
                    fallbacks += search['fallback_used']
                    for candidate in candidates:
                        candidate.update(scenario=scene.name, window=index + 1)
                    all_candidates.extend(candidates)
                else:
                    selected, search = a0, {'fallback_used': False, 'feasible_count': None}
                next_state, result = transition(state, selected, scene, paper, design, interval)
                delta = action_change(previous, selected, paper, design)
                reward = reward_components(result, delta, design)
                outcomes.append(result)
                all_rows.append({
                    'scenario': scene.name, 'strategy': strategy, 'window': index + 1,
                    'start_s': state.time_s, 'end_s': next_state.time_s,
                    **asdict(selected), 'action_change': delta,
                    **{k: v for k, v in result.items() if k not in ('drops',)},
                    'drops_json': json.dumps(result['drops'], sort_keys=True),
                    'reward': reward['total'], 'feasible': feasible(result, paper),
                    'fallback_used': search['fallback_used'],
                    'predicted_feasible_candidates': search['feasible_count'],
                })
                state, previous = next_state, selected
            summary = aggregate(outcomes)
            summary.update(scenario=scene.name, strategy=strategy, candidate_evaluations=evaluations,
                           fallback_decisions=fallbacks, pending_at_end=sum(len(q) for q in (state.source, state.radio, state.uart)))
            summaries.append(summary)
            print(f'  {summary["decoded_fps"]:.3f} fps, {summary["latency_ms"]:.3f} ms; {evaluations} evaluations', flush=True)
            # Runtime is reported only as local computer execution, never as drone timing.
            print(f'  Local elapsed: {perf_counter() - started:.3f} s', flush=True)
    write_csv(output / 'new_reference_trajectories.csv', all_rows)
    write_csv(output / 'new_reference_summary.csv', summaries)
    if all_candidates:
        write_csv(output / 'all_candidate_scores.csv', all_candidates)
    comparisons = []
    for row in hardware:
        predicted = next(s for s in summaries if s['scenario'] == row['scenario'] and s['strategy'] == 'fixed')
        for metric in ('decoded_fps', 'bitrate_kbps', 'psnr_y_db', 'latency_ms'):
            measured = float(row[metric])
            comparisons.append({'scenario': row['scenario'], 'metric': metric, 'hardware_aggregate': measured,
                                'new_reference_output': predicted[metric],
                                'relative_difference_percent': 100 * (predicted[metric] - measured) / measured,
                                'interpretation': 'in-sample closure diagnostic, not independent validation or historical 2.8-percent result'})
    write_csv(output / 'new_baseline_vs_aggregate.csv', comparisons)
    files = [ROOT / 'data/hardware/aggregate_measurements.csv', ROOT / 'configs/paper_config.json',
             args.design, ROOT / 'src/dect_cmdp/reference_dynamics.py', ROOT / 'src/dect_cmdp/reference_reward.py',
             Path(__file__)]
    write_json(output / 'run_manifest.json', {
        'version': design['version'], 'python': platform.python_version(),
        'platform': platform.platform(),
        'input_sha256': {str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in files},
        'historical_model_csvs_used': False, 'new_hardware_measurements': False,
        'stochastic_forecast_rule': 'Independent fixed planning and execution seeds; no future execution loss outcomes supplied to candidate evaluation',
        'windows': '12 half-open simulation windows per scenario; 13 endpoints, not 13 full transition intervals',
    })
    if args.plots:
        plot_results(all_rows, output)
    print('Output:', output)


def plot_results(rows, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    for scene in ('static', 'dynamic'):
        fig, axes = plt.subplots(2, 2, figsize=(9, 6.5), layout='constrained')
        for ax, (metric, label) in zip(axes.flat, (
            ('decoded_fps', 'Decoded images/s'), ('latency_ms', 'Mean latency (ms)'),
            ('psnr_y_db', 'PSNR-Y proxy (dB)'), ('queue_pressure', 'Peak queue occupancy / capacity'),
        )):
            for strategy, color, text in (('fixed', '#174a8b', 'Fixed reference'),
                                          ('full_action', '#b6272d', 'New full-action schedule')):
                subset = [r for r in rows if r['scenario'] == scene and r['strategy'] == strategy]
                if subset:
                    ax.plot([r['end_s'] for r in subset], [r[metric] for r in subset],
                            marker='o', ms=3, lw=1.7, color=color, label=text)
            if metric == 'latency_ms':
                ax.axhline(500, color='0.4', ls='--', lw=1, label='500-ms limit')
            ax.set(xlabel='Time (s)', ylabel=label)
            ax.grid(alpha=0.2)
        handles, labels = axes[0, 1].get_legend_handles_labels()
        fig.legend(handles, labels, loc='outside lower center', ncol=3, frameon=False)
        fig.suptitle(f'{scene.capitalize()} scene: new reference-model experiment')
        fig.savefig(output / f'new_reference_{scene}.pdf')
        fig.savefig(output / f'new_reference_{scene}.png', dpi=180)
        plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--design', type=Path, default=ROOT / 'configs/documented_reference_v2.json')
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'results/documented_reference_v2')
    parser.add_argument('--skip-schedule', action='store_true')
    parser.add_argument('--plots', action='store_true')
    run(parser.parse_args())

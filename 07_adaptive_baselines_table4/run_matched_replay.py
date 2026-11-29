"""New matched executable-model replay of archived FA; not historical FA regeneration.

The original Table 4 remains a separately reproduced OLS sensitivity analysis.
This experiment replays its first twelve archived actions on the supplied NEW
action-dependent reference model, sharing the model and exogenous source-demand
schedule with RB, FR, and QF. See protocol.json for the additional load mapping.
"""
from pathlib import Path
import argparse
from dataclasses import asdict, replace
import hashlib
import json
import math
from statistics import fmean
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
REFERENCE = ROOT / 'reference'
sys.path.insert(0, str(REFERENCE / 'src'))
from dect_cmdp.io import load_json, read_csv, write_csv, write_json
from dect_cmdp.model import Action
from dect_cmdp.reference_dynamics import ChainState, baseline_action, feasible, identify_aggregate_parameters, transition
from dect_cmdp.reference_reward import action_change, reward_components
from dect_cmdp.schedule import action_catalog
from dect_cmdp.sensitivity import qarc_inspired_sensitivity

STRATEGIES = ('FA_replay', 'RB', 'FR', 'QF')


def digest(value):
    return hashlib.sha256(repr(value).encode()).hexdigest()


def reactive_action(previous, last, a0, levels):
    if last is None:
        return a0, 'initial_a0'
    index = levels.index(previous.bitrate_kbps)
    if last['latency_ms'] >= 500 or last['queue_pressure'] >= 0.75 or last['decodable_fraction'] < 1:
        return replace(a0, bitrate_kbps=levels[max(0, index-1)]), 'decrease_or_lower_limit'
    if last['latency_ms'] <= 450 and last['queue_pressure'] <= 0.5 and last['decodable_fraction'] == 1:
        return replace(a0, bitrate_kbps=levels[min(len(levels)-1, index+1)]), 'increase_or_upper_limit'
    return replace(a0, bitrate_kbps=previous.bitrate_kbps), 'hold_hysteresis'


def archived_action(row):
    return Action(int(row['target_bitrate_kbps']), int(row['target_fps']), int(row['gop_images']),
                  int(row['aggregation_records']), row['recovery_mode'])


def run_case(scene, strategy, delta, profile, paper, design, actions, a0, constant=False):
    state, previous = ChainState(), a0
    outcomes, rows, candidates, applied = [], [], [], []
    rate_actions = tuple(replace(a0, bitrate_kbps=r) for r in paper['action_space']['bitrate_kbps'])
    action_ids = {a: i for i, a in enumerate(actions)}
    dt, windows = scene.duration_s / 12, 12
    base_rate = 8 * scene.decoded_image_mean_bytes * scene.available_image_fraction * paper['video']['target_fps'] / 1000
    evaluations = fallbacks = switches = switches_after_first = 0
    prediction_checks = conservation_checks = 0
    for window in range(windows):
        start = state
        source_rate = base_rate if constant else float(profile[window]['encoded_bitrate_demand_kbps'])
        scale = (1 + delta) * source_rate / base_rate
        current_scene = replace(scene, decoded_image_mean_bytes=scene.decoded_image_mean_bytes*scale)
        assert math.isclose(current_scene.decoded_image_mean_bytes / scene.decoded_image_mean_bytes,
                            scale, rel_tol=1e-14, abs_tol=1e-14)
        selected_predicted = None
        count, fallback, feasible_count = 0, False, None
        if strategy == 'FA_replay':
            selected, rule = archived_action(profile[window]), 'archived_full_action_sequence_replayed'
            assert selected in action_ids
        elif strategy == 'RB':
            selected, rule = reactive_action(previous, outcomes[-1] if outcomes else None,
                                             a0, paper['action_space']['bitrate_kbps'])
        else:
            catalog = rate_actions if strategy == 'FR' else actions
            best, selected = None, None
            predicted_by_action = {}
            case_candidates = []
            for index, action in enumerate(catalog):
                _, result = transition(state, action, current_scene, paper, design, dt,
                                       design['execution']['planning_loss_seed'])
                result['cpu_cost'] = len(catalog)/432
                change = action_change(previous, action, paper, design)
                terms = reward_components(result, change, design)
                ok = feasible(result, paper)
                predicted_by_action[action] = result
                candidate = {
                    'scene': scene.name, 'constant_control': constant, 'perturbation_percent': round(100*delta),
                    'strategy': strategy, 'window': window+1, 'action_id': action_ids[action],
                    **asdict(action), 'predicted_feasible': ok, 'predicted_reward': terms['total'],
                    'predicted_psnr_y_db': result['psnr_y_db'], 'predicted_latency_ms': result['latency_ms'],
                    'predicted_queue_pressure': result['queue_pressure'], 'predicted_video_age_ms': result['video_age_ms'],
                    'predicted_decodable_fraction': result['decodable_fraction'],
                    'predicted_decoded_fps': result['decoded_fps'], 'action_change': change,
                }
                case_candidates.append(candidate)
                if not ok:
                    continue
                key = ((-terms['total'], result['queue_pressure'], result['video_age_ms'], change, index)
                       if strategy == 'FR' else
                       (-result['psnr_y_db'], result['latency_ms'], result['queue_pressure'],
                        result['video_age_ms'], change, index))
                if best is None or key < best:
                    selected, best = action, key
            count = len(catalog)
            feasible_count = sum(r['predicted_feasible'] for r in case_candidates)
            if selected is None:
                fallback = True
                selected = (replace(a0, bitrate_kbps=150) if strategy == 'FR' else
                            replace(a0, bitrate_kbps=150, frame_rate_fps=6, gop_images=3, aggregation_records=4))
            selected_predicted = predicted_by_action[selected]
            assert fallback == (feasible_count == 0)
            assert fallback or feasible(selected_predicted, paper)
            for candidate in case_candidates:
                candidate['selected'] = candidate['action_id'] == action_ids[selected]
            candidates.extend(case_candidates)
            rule = 'same_reward_over_four_rates' if strategy == 'FR' else 'maximum_quality_among_feasible_joint_actions'
        state, result = transition(state, selected, current_scene, paper, design, dt)
        result['cpu_cost'] = count/432
        result['cpu_cost_kind'] = ('candidate_enumeration_proxy_over_432; replay-selection cost not estimated'
                                   if strategy == 'FA_replay' else 'candidate_enumeration_proxy_over_432')
        if selected_predicted is not None:
            for field in ('decoded_images', 'decoded_bytes', 'psnr_y_db', 'latency_ms', 'queue_pressure',
                          'video_age_ms', 'decodable_fraction', 'generated_images', 'pending_images'):
                assert math.isclose(result[field], selected_predicted[field], rel_tol=1e-12, abs_tol=1e-9), field
            prediction_checks += 1
        change = action_change(previous, selected, paper, design)
        terms = reward_components(result, change, design)
        changed = selected != previous
        switches += changed
        switches_after_first += changed and window > 0
        evaluations += count
        fallbacks += fallback
        initial_pending = sum(len(q) for q in (start.source, start.radio, start.uart))
        classified = result['decoded_images'] + result['invalid_forwarded'] + sum(result['drops'].values()) + result['pending_images']
        assert initial_pending + result['generated_images'] == classified
        assert state.generated_count == start.generated_count + result['generated_images']
        # transition copies old jobs with their encoded sizes: each surviving ID keeps its original size.
        old_jobs = {j.image_id: j for q in (start.source, start.radio, start.uart) for j in q}
        for q in (state.source, state.radio, state.uart):
            for job in q:
                if job.image_id in old_jobs:
                    assert job.encoded_bytes == old_jobs[job.image_id].encoded_bytes
                    assert job.aggregation == old_jobs[job.image_id].aggregation
        conservation_checks += 1
        row = {
            'scene': scene.name, 'constant_control': constant, 'perturbation_percent': round(100*delta),
            'strategy': strategy, 'window': window+1, 'start_s': start.time_s, 'end_s': state.time_s,
            'nominal_source_demand_kbps': source_rate, 'perturbed_source_demand_kbps': (1+delta)*source_rate,
            'reference_frame_size_scale': scale, 'reference_frame_mean_bytes': current_scene.decoded_image_mean_bytes,
            'rule': rule, **{'selected_'+k: v for k,v in asdict(selected).items()},
            'action_id': action_ids[selected], 'changed_from_previous': changed,
            'feasible': feasible(result, paper), 'fallback_used': fallback,
            'actually_evaluated_candidate_transitions': count,
            'full_controller_selection_evaluations': None if strategy == 'FA_replay' else count,
            'predicted_feasible_candidates': feasible_count,
            'action_change': change, 'reward': terms['total'],
            **{'reward_'+k: v for k,v in terms.items() if k != 'total'},
            **{k: v for k,v in result.items() if k != 'drops'},
            'drops_json': json.dumps(result['drops'],sort_keys=True),
            'initial_pending_images': initial_pending, 'conservation_passed': True,
            'no_decoded_images_in_window': result['decoded_images']==0,
            'latency_is_age_substitute_without_decoded_images': result['decoded_images']==0,
            'quality_is_zero_placeholder_without_decoded_images': result['decoded_images']==0,
            'previous_observed_latency_ms': outcomes[-1]['latency_ms'] if outcomes else None,
        }
        rows.append(row)
        outcomes.append(result)
        applied.append(tuple(asdict(selected).values()))
        previous = selected
    count = sum(r['decoded_images'] for r in outcomes)
    duration = sum(r['duration_s'] for r in outcomes)
    assert math.isclose(state.time_s, scene.duration_s)
    summary = {
        'scene': scene.name, 'constant_control': constant, 'perturbation_percent': round(100*delta), 'strategy': strategy,
        'duration_s': duration, 'window_count': windows,
        'mean_input_demand_kbps': fmean(r['perturbed_source_demand_kbps'] for r in rows),
        'decoded_images': count, 'decoded_fps': count/duration,
        'reconstructed_bitrate_kbps': 8*sum(r['decoded_bytes'] for r in outcomes)/(1000*duration),
        'frame_weighted_psnr_y_db': sum(r['psnr_y_db']*r['decoded_images'] for r in outcomes)/count if count else 0,
        'frame_weighted_latency_ms': sum(r['latency_ms']*r['decoded_images'] for r in outcomes)/count if count else None,
        'window_mean_psnr_y_db': fmean(r['psnr_y_db'] for r in outcomes),
        'window_mean_latency_ms': fmean(r['latency_ms'] for r in outcomes),
        'no_decoding_windows': sum(r['decoded_images']==0 for r in outcomes),
        'decoding_window_mean_psnr_y_db': fmean(r['psnr_y_db'] for r in outcomes if r['decoded_images']>0) if count else None,
        'decoding_window_mean_latency_ms': fmean(r['latency_ms'] for r in outcomes if r['decoded_images']>0) if count else None,
        'decoding_window_latency_violations': sum(r['latency_ms']>500 for r in outcomes if r['decoded_images']>0),
        'window_mean_end_queue_pressure': fmean(r['end_queue_pressure'] for r in outcomes),
        'peak_queue_pressure': max(r['queue_pressure'] for r in outcomes),
        'window_latency_violations': sum(r['latency_ms']>500 for r in outcomes),
        'window_latency_violation_percent': 100*sum(r['latency_ms']>500 for r in outcomes)/windows,
        'feasible_windows': sum(feasible(r,paper) for r in outcomes),
        'invalid_forwarded': sum(r['invalid_forwarded'] for r in outcomes),
        'generated_images': sum(r['generated_images'] for r in outcomes),
        'dropped_images': sum(sum(r['drops'].values()) for r in outcomes),
        'pending_images_at_end': sum(len(q) for q in (state.source,state.radio,state.uart)),
        'mean_reward': fmean(r['reward'] for r in rows),
        'actually_evaluated_candidate_transitions': evaluations,
        'full_controller_selection_evaluations': None if strategy=='FA_replay' else evaluations,
        'fallback_decisions': fallbacks,
        'action_switches_including_initial': switches, 'action_switches_between_windows': switches_after_first,
        'applied_action_digest': digest(applied),
        'evidence': 'new_common_model_replay; not_original_Table4_predictions_or_hardware_measurements',
    }
    assert summary['generated_images']==summary['decoded_images']+summary['invalid_forwarded']+summary['dropped_images']+summary['pending_images_at_end']
    if strategy == 'FA_replay':
        assert applied == [tuple(asdict(archived_action(p)).values()) for p in profile[:12]]
    checks = {'conservation_windows':conservation_checks,'prediction_execution_matches':prediction_checks,
              'end_time_s':state.time_s,'generated_image_conservation':True,
              'archived_schedule_match':strategy!='FA_replay' or applied==[tuple(asdict(archived_action(p)).values()) for p in profile[:12]]}
    return summary, rows, candidates, asdict(state), checks


def verify_sources():
    local=load_json(ROOT/'local_input_sha256.json')
    for path, expected in local.items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==expected,path
    original_manifest=ROOT/'protected_source_hashes.json'
    hashes=load_json(original_manifest) if original_manifest.is_file() else {}
    for path, expected in hashes.items():
        # Copies are sufficient on another computer; verify originals too when available.
        if Path(path).is_file():
            assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==expected, path
    return {'packaged_inputs':len(local),'originals_available':sum(Path(p).is_file() for p in hashes)}


def run(output, skip_controls=False):
    output.mkdir(parents=True,exist_ok=True)
    protected=verify_sources()
    paper=load_json(REFERENCE/'configs/paper_config.json')
    design=load_json(REFERENCE/'results/documented_reference_v2/resolved_design.json')
    scenes=identify_aggregate_parameters(read_csv(REFERENCE/'data/hardware/aggregate_measurements.csv'),paper)
    scene=next(s for s in scenes if s.name=='dynamic')
    assert math.isclose(8*scene.decoded_image_mean_bytes*scene.available_image_fraction*10/1000,261.5)
    profile=read_csv(ROOT/'inputs/schedule_trace.csv')
    assert [float(r['time_s']) for r in profile]==list(range(0,181,15))
    actions=tuple(action_catalog(REFERENCE/'configs/paper_config.json'))
    assert len(actions)==432
    a0=baseline_action(paper)
    historical,hist_stats=qarc_inspired_sensitivity(ROOT/'inputs/schedule_trace.csv')
    archived=read_csv(ROOT/'inputs/archived_table4.csv')
    assert len(historical)==len(archived)==3
    for current,old in zip(historical,archived):
        for field,value in current.items():
            assert math.isclose(value,float(old[field]),rel_tol=1e-12,abs_tol=1e-10),(field,value,old[field])
    write_csv(output/'historical_table4_reproduced.csv',historical)
    write_json(output/'historical_table4_statistics.json',hist_stats)
    summaries,trajectories,candidates,states,checks=[],[],[],[],[]
    for delta in (-0.1,0,0.1):
        for strategy in STRATEGIES:
            summary,rows,scores,state,check=run_case(scene,strategy,delta,profile,paper,design,actions,a0)
            summaries.append(summary);trajectories.extend(rows);candidates.extend(scores)
            states.append({'perturbation_percent':round(100*delta),'strategy':strategy,'state':state})
            checks.append({'perturbation_percent':round(100*delta),'strategy':strategy,**check})
            print(f"{round(100*delta):+d}% {strategy}: {summary['decoded_fps']:.8f} fps; decoded-frame weighted {summary['frame_weighted_latency_ms']:.8f} ms/{summary['frame_weighted_psnr_y_db']:.8f} dB; {summary['feasible_windows']}/12 feasible; no-decoding windows {summary['no_decoding_windows']}; fallbacks {summary['fallback_decisions']}",flush=True)
    diffs=[]
    for delta in (-10,0,10):
        fa=next(r for r in summaries if r['strategy']=='FA_replay' and r['perturbation_percent']==delta)
        for other in (r for r in summaries if r['strategy']!='FA_replay' and r['perturbation_percent']==delta):
            diffs.append({'perturbation_percent':delta,'comparator':other['strategy'],
                          **{'fa_minus_comparator_'+k:fa[k]-other[k] for k in
                             ('decoded_fps','window_mean_psnr_y_db','window_mean_latency_ms',
                              'frame_weighted_psnr_y_db','frame_weighted_latency_ms','mean_reward','window_latency_violation_percent')}})
    constant_checks=[]
    if not skip_controls:
        prior=read_csv(ROOT/'inputs/prior_adaptive_summary.csv')
        mapping={'RB':'reactive_bitrate','FR':'feasible_rate_only','QF':'quality_first_feasible'}
        fields={'decoded_images':'decoded_images','decoded_fps':'decoded_fps','reconstructed_bitrate_kbps':'bitrate_kbps',
                'frame_weighted_psnr_y_db':'psnr_y_db','frame_weighted_latency_ms':'latency_ms',
                'peak_queue_pressure':'peak_queue_pressure','invalid_forwarded':'invalid_forwarded',
                'window_latency_violations':'window_latency_violations','feasible_windows':'feasible_windows',
                'fallback_decisions':'fallback_decisions','mean_reward':'mean_reward',
                'action_switches_between_windows':'action_switches_between_windows'}
        for test_scene in scenes:
            for strategy in ('RB','FR','QF'):
                summary,_,_,_,check=run_case(test_scene,strategy,0,profile,paper,design,actions,a0,constant=True)
                old=next(r for r in prior if r['scenario']==test_scene.name and r['strategy']==mapping[strategy])
                for new_key,old_key in fields.items():
                    assert math.isclose(summary[new_key],float(old[old_key]),rel_tol=1e-12,abs_tol=1e-9),(test_scene.name,strategy,new_key,summary[new_key],old[old_key])
                assert summary['applied_action_digest']==old['applied_action_digest']
                constant_checks.append({'scene':test_scene.name,'strategy':strategy,'numeric_fields':list(fields),'action_digest_match':True})
                print(f"constant-load regression {test_scene.name}/{strategy}: PASS",flush=True)
    write_csv(output/'summary.csv',summaries)
    write_csv(output/'trajectories.csv',trajectories)
    write_csv(output/'candidate_scores.csv',candidates)
    write_csv(output/'differences_vs_fa_replay.csv',diffs)
    write_json(output/'final_states.json',states)
    write_json(output/'verification.json',{'historical_table4_reproduced':True,'protected_original_files':protected,
               'run_checks':checks,'constant_load_regression_controls':constant_checks,
               'constant_load_regression_controls_skipped':skip_controls})
    protocol={
        'scope':'NEW common executable-model benchmark of archived FA action replay versus RB/FR/QF. Not independent regeneration of historical FA, not original Table4 response curves, not hardware results.',
        'historical_procedure':'Original Table4 is OLS fits to archived outputs at13 epochs; this script reproduces it separately before the new experiment.',
        'scene':'dynamic','duration_s':180,'decision_windows':12,'window_s':15,'time_convention':'Apply archived source demand and FA action at the left endpoint t=0,...,165. t=180 is terminal observation, not a thirteenth executed decision.',
        'perturbations':[-0.1,0,0.1],
        'source_mapping':'NEW declared assumption: multiply the original calibrated dynamic mean encoded-frame size by (1+delta)*B_i/261.5, where B_i is the archived input load at the start of the window and261.5kbps is the measured a0 dynamic reconstructed bitrate. The input load is exogenous; actual generated/transmitted bitrate still depends on the selected action, GOP and queue outcomes.',
        'new_window_mean_input_load_kbps':[fmean(float(r['encoded_bitrate_demand_kbps']) for r in profile[:12])*(1+d) for d in (-.1,0,.1)],
        'historical_thirteen_epoch_mean_input_load_kbps':fmean(float(r['encoded_bitrate_demand_kbps']) for r in profile),
        'calibration':'a0 parameters, reference PSNR, latency offset, availability, reward and closure parameters unchanged; no fitting to archived FA outcomes.',
        'quality_assumption':'Original action-dependent quality law unchanged. Additional source-load scaling affects size/transport, not reference quality; no new source-complexity/quality law is inferred.',
        'state':'Empty initial queues; previous action a0. Full queues, references, phase and fractional generation credits persist. Jobs already generated retain their own size/aggregation.',
        'forecast':'FR and QF see current source-size factor and assume persistence for one window. They receive no future source samples or future execution outcomes.',
        'FA_replay':'Apply exact first12 action rows of schedule_trace.csv unchanged for each perturbation. This is an open-loop replay of the archived FA sequence, NOT rerunning unavailable historical closed-loop optimizer and NOT substituting H1. Replay enumerates no candidates; full FA decision cost is unknown, not zero.',
        'RB':'First a0; one bitrate rung down if previous mean latency>=500ms OR peak pressure>=.75 OR decodable fraction<1. Up if latency<=450ms AND peak pressure<=.5 AND fraction==1. Else hold; clamp150..300; other fields a0.',
        'FR':'Four bitrate-only actions; original reward and deterministic feasibility filter, queue/age/change/catalog tie order.',
        'QF':'432 joint actions, same feasibility filter; maximize predicted PSNR, ties by lower latency, queue, video age, action change, catalog order.',
        'fallback':'FR:(150,10,3,10,idr_gated); QF:(150,6,3,4,idr_gated); record any fallback without certifying its feasibility.',
        'catalog_size':432,'enumeration_budget':432,'cpu_proxy':'Candidate evaluations/432, not physical CPU utilization, time or energy.',
        'aggregation':'Use decoded-frame-weighted quality and latency for video-performance presentation, accompanied by delivered fps and no-decoding-window counts. Equal-window means are also exported for audit but can include model placeholders in a no-decoding window. FPS uses total decoded images/180s. Modeled feasibility checks window latency, event-level queue peak and decodability. Not historical13-epoch aggregation.',
        'no_decoding_convention':'If no image is decoded during a window, unchanged reference transition sets PSNR=0 and latency=video_age_ms, the end-window age indicator already including the calibrated offset. These are control/failure placeholders, not image-quality or transport-latency observations. They remain in raw equal-window means and reward, but carry zero weight in decoded-frame-weighted video metrics. Report no_decoding_windows explicitly. decoding_window_* means exclude those windows. window_latency_violations includes the age-substitute failures; decoding_window_latency_violations does not.',
        'design':design,'base_scene':asdict(scene),
        'limitations':['Original historical action-dependent generator unavailable.','Source load-to-size mapping is an added modeling assumption.','FA schedule replay is fixed across perturbations, whereas RB/FR/QF make new decisions.','No new measured error bound follows from this simulation.','Historical and new Table4 values must not be numerically pooled.'],
        'script_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    write_json(output/'protocol.json',protocol)
    assert verify_sources()==protected
    write_json(output/'SHA256SUMS.json',{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(output.iterdir()) if p.is_file() and p.name!='SHA256SUMS.json'})


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'results')
    parser.add_argument('--skip-controls',action='store_true')
    args=parser.parse_args()
    run(args.output,args.skip_controls)

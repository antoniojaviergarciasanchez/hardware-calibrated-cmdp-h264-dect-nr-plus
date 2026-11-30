"""Matched horizon study: frozen individual calibrations and exact 434-action union.
No fitting during planning; no new hardware measurements or resource benchmark.
"""
from pathlib import Path
from dataclasses import asdict,replace
from copy import deepcopy
from math import ceil
from hashlib import sha256
import argparse,csv,json,sys,statistics,platform
from time import perf_counter
ROOT=Path(__file__).resolve().parent;PKG=ROOT/'reproducibility'
sys.path[:0]=[str(PKG/'src'),str(PKG/'scripts')]
from dect_cmdp import reference_dynamics_fixed_extension as model
from dect_cmdp import reference_dynamics as original
from dect_cmdp.bounded_planning import plan_beam,beam_transition_bound
from dect_cmdp.reference_reward import reward_components,action_change as original_change
from dect_cmdp.schedule import action_catalog
from dect_cmdp.io import load_json,read_csv,write_csv,write_json
from run_documented_reference import aggregate
BASE_PAPER=load_json(PKG/'configs/paper_config.json')
BASE_DESIGN=load_json(ROOT/'inputs/resolved_design.json')
PAPER=deepcopy(BASE_PAPER)
PAPER['action_space']['frame_rate_fps']=sorted(set(PAPER['action_space']['frame_rate_fps']+[7,11]))
PAPER['action_space']['gop_images']=sorted(set(PAPER['action_space']['gop_images']+[4,5]))
A0=model.baseline_action(PAPER)
A1=replace(A0,bitrate_kbps=150,frame_rate_fps=7,gop_images=4)
A2=replace(A0,bitrate_kbps=250,frame_rate_fps=11,gop_images=5)
ORIGINAL_ACTIONS=tuple(action_catalog(PKG/'configs/paper_config.json'))
ACTIONS=ORIGINAL_ACTIONS+(A1,A2)
assert len(set(ACTIONS))==434
FIELDS=['bitrate_kbps','frame_rate_fps','gop_images','aggregation_records']
RANGES=[150,4,7,6]

def change(prev,action):
    terms=[abs(getattr(action,k)-getattr(prev,k))/r for k,r in zip(FIELDS,RANGES)]
    terms.append(float(prev.recovery_mode!=action.recovery_mode))
    return sum(w*x for w,x in zip(BASE_DESIGN['action_change']['component_weights'],terms))

def transition(state,action,scene,design,dt,loss_seed=None):
    # All decision boundaries are multiples of5s/15s and lie on both10Hz/11Hzgrids.
    # Rebase only the capture-clock index; preserve credits, jobs, references andphase.
    clock=max(PAPER['video']['target_fps'],action.frame_rate_fps)
    assert abs(state.time_s-round(state.time_s))<1e-9
    state=replace(state,next_tick=ceil(state.time_s*clock-model.EPS))
    return model.transition(state,action,scene,PAPER,design,dt,loss_seed)

def params(fit):
    saved=load_json(ROOT/'inputs'/f'{fit}_parameters.json')
    if fit=='a0_control':
        scenes=model.identify_aggregate_parameters(read_csv(PKG/'data/hardware/aggregate_measurements.csv'),BASE_PAPER)
        offset=BASE_DESIGN['execution']['latency_offset_ms']
    else:
        scenes=[model.SceneParameters(**s) for s in saved['scenes']]
        offset=saved['latency_offset_ms']
    design=deepcopy(BASE_DESIGN);design['execution']['latency_offset_ms']=offset
    return scenes,design

def verify():
    # Numerical compatibility for fixed trajectories underall3 fits andall3 anchors.
    max_delta=0.;checks=0
    for fit in ['a0_control','a1_only','a2_only']:
        scenes,design=params(fit)
        for scene in scenes:
            dt=scene.duration_s/12
            for action in [A0,A1,A2]:
                raw=model.ChainState();adapt=model.ChainState()
                for k in range(12):
                    raw,ra=model.transition(raw,action,scene,PAPER,design,dt)
                    adapt,rb=transition(adapt,action,scene,design,dt)
                    assert asdict(raw)==asdict(adapt) and ra==rb
                    checks+=1
            # Oldtransition is bit-identical onoldcatalog arbitraryactionsequences.
            raw=original.ChainState();adapt=model.ChainState()
            sequence=[A0,ORIGINAL_ACTIONS[0],ORIGINAL_ACTIONS[111],ORIGINAL_ACTIONS[-1]]*3
            for action in sequence:
                raw,ra=original.transition(raw,action,scene,BASE_PAPER,design,dt)
                adapt,rb=transition(adapt,action,scene,design,dt)
                assert asdict(raw)==asdict(adapt) and ra==rb
            # Bothclockchange directions, queuedjobs andaccounting preserved.
            state=model.ChainState()
            for action in [A0,A2,A1,A2,A0,A1]*2:
                initial=sum(len(getattr(state,n)) for n in ['source','radio','uart'])
                new,row=transition(state,action,scene,design,dt)
                classified=row['decoded_images']+row['invalid_forwarded']+sum(row['drops'].values())
                assert initial+row['generated_images']==classified+row['pending_images']
                assert all(job.capture_s>=-1e-9 and job.capture_s<new.time_s+1e-9 for n in ['source','radio','uart'] for job in getattr(new,n))
                state=new
    max_change=0
    for p in ACTIONS:
        for a in ACTIONS:
            v=change(p,a);assert 0<=v<=1+1e-12
            max_change=max(max_change,v)
            if p in ORIGINAL_ACTIONS and a in ORIGINAL_ACTIONS:
                assert abs(v-original_change(p,a,BASE_PAPER,BASE_DESIGN))<1e-15
    write_json(ROOT/'preflight_verification.json',{'fixed_trajectory_window_checks':checks,'fixed_trajectories_and_states_bit_identical':True,'original_action_sequences_match_original_transition':True,'bidirectional_clock_switches_valid':True,'image_conservation_checks_pass':True,'original_reward_normalization_preserved':True,'all_434_squared_action_change_pairs_bounded':True,'max_action_change':max_change})
    protocol={'date':'2026-11-24','reference_letter':'inputs/Carta_respuesta_revisores_ES_v1.docx','calibrations':['a0_control','a1_only','a2_only'],'joint_calibration_used':False,'calibration_during_planning':False,'primary_catalog':'original432plusEXACTa1anda2;434total,not1200Cartesianproduct','control':'Original432actions witha0calibration andsameadapter forreproduction','actions':{'a0':asdict(A0),'a1':asdict(A1),'a2':asdict(A2)},'initialization':'emptyqueues andpreviousactiona0 inALLruns, isolatescalibrationeffects','windows':{'static':{'count':12,'duration_s':5},'dynamic':{'count':12,'duration_s':15}},'horizons':[1,2,3],'beam_width':8,'discount':.95,'budget':{'432':7344,'434':7378},'normalized_change_ranges':dict(zip(FIELDS,RANGES)),'clock':'Each5s/15sdecisionboundary is onboth10Hzand11Hzgrids;rebase next_tick=ceil(time*max(10,F)-EPS);preserveframe/availabilitycredits,queuedjobs,GOPandreferences. Notagenericnonalignedswitchingrule.','forecast':'samecalibratedscenepersistence,nofutureexecutionoutcomes','decision':'applyfirstplannedaction,truncatehorizonatend','evidence':'event-modelpredictionsnotnewdroneexperiments; noadaptivehardwareerrorresidualcanbecalculated','runtime':'walltimesloggedfortraceabilityonly;parallelprocesses,noresourcebenchmarkorenergymeasurement','frozen_design':BASE_DESIGN}
    write_json(ROOT/'protocol.json',protocol)
    write_json(ROOT/'catalog_434.json',[asdict(a) for a in ACTIONS])
    print('PREFLIGHT PASS',flush=True)

def run(fit,catalog):
    scenes,design=params(fit)
    actions=ACTIONS if catalog==434 else ORIGINAL_ACTIONS
    budget=beam_transition_bound(len(actions),3,8)
    out=ROOT/'results'/f'{fit}_catalog{catalog}';out.mkdir(parents=True,exist_ok=True)
    summaries=[];trajectories=[];decisions=[];paths=[]
    for scene in scenes:
        dt=scene.duration_s/12
        for h in [1,2,3]:
            state=model.ChainState();prev=A0;outcomes=[];times=[];evaluations=0;failures=0;applied=[];n_a1=n_a2=0
            print(f'START {fit} C{catalog} {scene.name} H{h}',flush=True)
            for k in range(12):
                steps=min(h,12-k);fraction=beam_transition_bound(len(actions),steps,8)/budget
                def predict(s,a):
                    nxt,r=transition(s,a,scene,design,dt,design['execution']['planning_loss_seed'])
                    r['cpu_cost']=fraction;return nxt,r
                def score(p,a,r):return reward_components(r,change(p,a),design)['total']
                def tie(p,a,r):return (r['queue_pressure'],r['video_age_ms'],change(p,a))
                start=perf_counter()
                plan=plan_beam(state,prev,actions,predict,score,lambda r:model.feasible(r,PAPER),.95,steps,8,budget,tie)
                times.append((perf_counter()-start)*1000)
                fail=plan.action is None
                action=plan.action if not fail else replace(A0,bitrate_kbps=150,frame_rate_fps=6,gop_images=3,aggregation_records=4)
                n_a1+=action==A1;n_a2+=action==A2
                new,row=transition(state,action,scene,design,dt)
                row['cpu_cost']=plan.transition_evaluations/budget
                row['cpu_cost_kind']='fraction of common candidate-evaluation budget, not CPU time'
                value=score(prev,action,row)
                outcomes.append(row);failures+=fail;evaluations+=plan.transition_evaluations
                action_tuple=tuple(asdict(action).values());applied.append(action_tuple)
                trajectories.append({'calibration':fit,'catalog_size':catalog,'scenario':scene.name,'horizon':h,'window':k+1,'start_s':state.time_s,'end_s':new.time_s,**asdict(action),'selected_target_bitrate_kbps':action.bitrate_kbps,'common_candidate_budget':budget,'is_a1':action==A1,'is_a2':action==A2,'feasible':model.feasible(row,PAPER),'fallback_used':fail,'action_change':change(prev,action),'reward':value,**{key:v for key,v in row.items() if key!='drops'},'drops_json':json.dumps(row['drops'],sort_keys=True)})
                decisions.append({'calibration':fit,'catalog_size':catalog,'scenario':scene.name,'horizon':h,'window':k+1,'requested_depth':steps,'planned_depth':len(plan.path),'candidate_evaluations':plan.transition_evaluations,'budget':budget,'wall_ms_not_benchmark':times[-1],'discounted_reward':plan.discounted_reward,'fallback_used':fail})
                paths.append({'calibration':fit,'catalog_size':catalog,'scenario':scene.name,'horizon':h,'window':k+1,'path':[asdict(a) for a in plan.path]})
                state,prev=new,action
                if (k+1)%3==0:print(f' {fit} C{catalog} {scene.name} H{h} window{k+1}/12',flush=True)
            s=aggregate(outcomes)
            s.update(calibration=fit,catalog_size=catalog,scenario=scene.name,horizon=h,beam_width=8,candidate_evaluations=evaluations,fallback_decisions=failures,feasible_windows=sum(model.feasible(r,PAPER) for r in outcomes),window_count=12,dropped_images=sum(sum(r['drops'].values()) for r in outcomes),pending_images_at_end=sum(len(getattr(state,n)) for n in ['source','radio','uart']),selected_a1_windows=n_a1,selected_a2_windows=n_a2,mean_reward=statistics.mean(r['reward'] for r in trajectories[-12:]),applied_action_digest=sha256(repr(applied).encode()).hexdigest(),evidence='modelpredictions,frozencalibration,notadaptivehardwaremeasurements')
            summaries.append(s)
            write_csv(out/'summary.csv',summaries);write_csv(out/'trajectories.csv',trajectories);write_csv(out/'decisions.csv',decisions);write_json(out/'planned_paths.json',paths)
            print('RESULT',fit,catalog,scene.name,h, 'fps',s['decoded_fps'],'Q',s['psnr_y_db'],'L',s['latency_ms'],'eval',evaluations,'a1/a2',n_a1,n_a2,flush=True)
    write_json(out/'run_metadata.json',{'python':sys.version,'platform':platform.platform(),'timing_use':'notbenchmark;processesmayruninparallel','script_sha256':sha256(Path(__file__).read_bytes()).hexdigest()})

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--verify',action='store_true');p.add_argument('--fit',choices=['a0_control','a1_only','a2_only']);p.add_argument('--catalog',type=int,choices=[432,434],default=434);a=p.parse_args()
    if a.verify:verify()
    if a.fit:run(a.fit,a.catalog)

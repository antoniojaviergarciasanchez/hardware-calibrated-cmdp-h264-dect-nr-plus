"""Compile the portable C core and compare it with archived Python experiments.
No ESP timing or power claims are inferred from host execution.
"""
from pathlib import Path
import ctypes as C
import csv, json, math, os, subprocess, sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'reference'))
import run_integration as ri
I=C.c_int; D=C.c_double; L=C.c_int64; S=C.c_size_t; B=C.c_bool; U=C.c_uint
def fields(names,kind):return [(n,kind) for n in names.split()]
class Action(C.Structure):_fields_=fields('bitrate_kbps frame_rate_fps gop_images aggregation_records recovery_mode',I)
class Job(C.Structure):_fields_=fields('image_id reference_id',L)+fields('capture_s',D)+fields('encoded_bytes records units aggregation',I)+fields('is_idr',B)+fields('psnr_y_db finish_s',D)
class Queue(C.Structure):_fields_=[('jobs',C.POINTER(Job)),('count',S),('capacity',S)]
class State(C.Structure):_fields_=fields('time_s',D)+fields('next_tick',L)+fields('frame_credit availability_credit',D)+fields('generated_count',L)+fields('gop_phase active_gop',I)+fields('previous_generated rx_reference decoder_reference',L)+fields('decoder_synchronized',B)+[('queues',Queue*3)]+fields('has_last_decoded',B)+fields('last_decoded_capture_s',D)
class Scene(C.Structure):_fields_=[('name',C.c_char_p)]+fields('duration_s available_image_fraction decoded_image_mean_bytes reference_psnr_y_db',D)
class Config(C.Structure):
    _fields_=fields('nominal_fps reference_bitrate_kbps reference_gop record_bytes payload_bytes h4dx_header_bytes application_limit_bytes',I)+fields('spi_clock_hz uart_baud',D)+fields('uart_bits_per_byte',I)+[('capacities',I*3)]+fields('occupancy_threshold latency_max_ms cpu_cost_max service_bps request_interval_ms delivery_ratio idr_p_ratio size_exponent quality_gain_db freshness_limit_ms latency_offset_ms',D)+fields('parameter_sets_present rebase_capture_clock',B)+fields('gamma',D)+[('change_weights',D*5),('change_ranges',D*4)]+fields('quality_weight latency_weight age_weight undecodable_weight change_weight quality_norm latency_norm age_norm',D)
class Outcome(C.Structure):_fields_=fields('duration_s',D)+fields('generated_images decoded_images',I)+fields('decoded_bytes',L)+fields('decoded_fps bitrate_kbps psnr_y_db latency_ms maximum_latency_ms queue_pressure end_queue_pressure video_age_ms decodable_fraction',D)+fields('invalid_forwarded forwarded_images',I)+fields('cpu_cost',D)+fields('internal_events',I)+[('drops',I*6)]+fields('pending_images',I)
class Plan(C.Structure):_fields_=fields('found',B)+fields('depth',U)+[('path',U*3)]+fields('transition_evaluations retained_sequences',S)+fields('discounted_reward',D)

build=ROOT/'build';build.mkdir(exist_ok=True)
libpath=build/('libcmdp.dylib' if sys.platform=='darwin' else 'libcmdp.so')
cmd=[os.environ.get('CC','cc'),'-std=c11','-O2','-Wall','-Wextra','-Werror','-fno-fast-math','-ffp-contract=off','-fPIC','-shared','-I'+str(ROOT/'include'),*[str(x) for x in sorted((ROOT/'src').glob('*.c'))],str(ROOT/'tests/abi.c'),'-lm','-o',str(libpath)]
subprocess.run(cmd,check=True)
lib=C.CDLL(str(libpath))
for n,t in [('state',State),('outcome',Outcome),('config',Config),('job',Job)]:
    fn=getattr(lib,'test_size_'+n);fn.restype=S;assert fn()==C.sizeof(t),(n,fn(),C.sizeof(t))
P=C.POINTER
lib.cmdp_catalog.argtypes=[P(Action),S,B];lib.cmdp_catalog.restype=S
lib.cmdp_state_init.argtypes=[P(State)];lib.cmdp_state_free.argtypes=[P(State),C.c_void_p]
lib.cmdp_load_calibration.argtypes=[U,U,P(Config),P(Scene)]
lib.cmdp_transition.argtypes=[P(State),P(Action),P(Scene),P(Config),D,B,P(State),P(Outcome),C.c_void_p]
lib.cmdp_plan.argtypes=[P(State),P(Action),P(Action),S,P(Scene),P(Config),D,U,U,S,P(Plan),C.c_void_p]
lib.cmdp_evaluation_bound.argtypes=[S,U,U];lib.cmdp_evaluation_bound.restype=S
lib.cmdp_action_change.argtypes=[P(Action),P(Action),P(Config)];lib.cmdp_action_change.restype=D
lib.cmdp_reward.argtypes=[P(Outcome),D,P(Config)];lib.cmdp_reward.restype=D
for h in (1,2,3):getattr(lib,f'cmdp_plan_h{h}').argtypes=[P(State),P(Action),P(Action),S,P(Scene),P(Config),D,U,P(Plan),C.c_void_p]
modes={'retain':0,'drop_old':1,'idr_gated':2}
dropnames=['source_overflow','radio_overflow','uart_overflow','stale','incomplete','recovery_gate']
checks=0;max_error=0.0
def action(a):return Action(a.bitrate_kbps,a.frame_rate_fps,a.gop_images,a.aggregation_records,modes[a.recovery_mode])
def tup(a):return tuple(getattr(a,k) for k,_ in Action._fields_)
def close(a,b,label):
    global checks,max_error
    checks+=1
    if isinstance(a,float) or isinstance(b,float):
        max_error=max(max_error,abs(a-b));assert math.isclose(a,b,rel_tol=2e-11,abs_tol=2e-8),(label,a,b,abs(a-b))
    else:assert a==b,(label,a,b)
def state_equal(c,p):
    for k in ['time_s','next_tick','frame_credit','availability_credit','generated_count','gop_phase','active_gop','decoder_synchronized']:
        close(getattr(c,k),getattr(p,k),'state.'+k)
    for k in ['previous_generated','rx_reference','decoder_reference']:close(getattr(c,k),getattr(p,k) if getattr(p,k)is not None else -1,k)
    close(c.has_last_decoded,p.last_decoded_capture_s is not None,'lastpresent')
    if c.has_last_decoded:close(c.last_decoded_capture_s,p.last_decoded_capture_s,'lastcapture')
    for i,name in enumerate(['source','radio','uart']):
        q=getattr(p,name);close(c.queues[i].count,len(q),'queuecount')
        for j,job in enumerate(q):
            cj=c.queues[i].jobs[j]
            for k,_ in Job._fields_:
                value=getattr(job,k);close(getattr(cj,k),-1 if value is None else value,'job.'+k)
def outcome_equal(c,p):
    for k,_ in Outcome._fields_:
        if k=='drops':
            for j,n in enumerate(dropnames):close(c.drops[j],p['drops'].get(n,0),'drops.'+n)
        else:close(getattr(c,k),p[k],'outcome.'+k)

def transition_check(c,p,ca,pa,cs,ps,cfg,design,dt,generate=True):
    out=Outcome();nxt=State();lib.cmdp_state_init(C.byref(nxt))
    code=lib.cmdp_transition(C.byref(c),C.byref(ca),C.byref(cs),C.byref(cfg),dt,generate,C.byref(nxt),C.byref(out),None)
    assert code==0,('transition status',code,tup(ca))
    if generate: pn,po=ri.transition(p,pa,ps,design,dt)
    else:pn,po=ri.model.transition(p,pa,ps,ri.PAPER,design,dt,generate=False)
    state_equal(nxt,pn);outcome_equal(out,po)
    return nxt,out,pn,po

fits=['a0_control','a1_only','a2_only']
catalog=(Action*434)();assert lib.cmdp_catalog(catalog,434,True)==434
assert [tup(a) for a in catalog]==[tup(action(a)) for a in ri.ACTIONS]
# Every published action from an empty state, every calibration and scene.
transition_cases=0
for f,fit in enumerate(fits):
    scenes,design=ri.params(fit)
    for si,scene in enumerate(scenes):
        cfg=Config();cs=Scene();assert lib.cmdp_load_calibration(f,si,C.byref(cfg),C.byref(cs))==0
        close(cfg.latency_offset_ms,design['execution']['latency_offset_ms'],'calibrationoffset')
        for k in ['duration_s','available_image_fraction','decoded_image_mean_bytes','reference_psnr_y_db']:close(getattr(cs,k),getattr(scene,k),'scene.'+k)
        c=State();lib.cmdp_state_init(C.byref(c));p=ri.model.ChainState()
        for i,pa in enumerate(ri.ACTIONS):
            n,o,pn,po=transition_check(c,p,catalog[i],pa,cs,scene,cfg,design,scene.duration_s/12)
            lib.cmdp_state_free(C.byref(n),None);transition_cases+=1
        # Cross-clock/recovery/GOP changes retain queued image identity.
        sequence=[ri.A0,ri.A2,ri.A1,ri.ORIGINAL_ACTIONS[-1],ri.ORIGINAL_ACTIONS[0],ri.A2]*2
        previous=ri.A0
        for pa in sequence:
            ca=action(pa);n,o,pn,po=transition_check(c,p,ca,pa,cs,scene,cfg,design,scene.duration_s/12)
            cc=lib.cmdp_action_change(C.byref(action(previous)),C.byref(ca),C.byref(cfg));close(cc,ri.change(previous,pa),'change')
            close(lib.cmdp_reward(C.byref(o),cc,C.byref(cfg)),ri.reward_components(po,ri.change(previous,pa),design)['total'],'reward')
            lib.cmdp_state_free(C.byref(c),None);c,p=n,pn;previous=pa;transition_cases+=1
        n,o,pn,po=transition_check(c,p,action(pa),pa,cs,scene,cfg,design,1.0,False)
        lib.cmdp_state_free(C.byref(c),None);lib.cmdp_state_free(C.byref(n),None);transition_cases+=1
        print('TRANSITIONS PASS',fit,scene.name,flush=True)

# Full trajectories AND full planned paths compared with archived Python runs.
decisions=0;runs=[]
for f,fit,count in [(0,'a0_control',432),(0,'a0_control',434),(1,'a1_only',434),(2,'a2_only',434)]:
    folder=ROOT/'reference/results'/f'{fit}_catalog{count}'
    rows=list(csv.DictReader((folder/'trajectories.csv').open()))
    dr=list(csv.DictReader((folder/'decisions.csv').open()))
    paths=json.loads((folder/'planned_paths.json').read_text())
    scenes,design=ri.params(fit)
    for si,scene in enumerate(scenes):
        for h in (1,2,3):
            cfg=Config();cs=Scene();lib.cmdp_load_calibration(f,si,C.byref(cfg),C.byref(cs))
            c=State();lib.cmdp_state_init(C.byref(c));p=ri.model.ChainState();previous=ri.A0;evals=0
            for k in range(12):
                match=lambda r:r['scenario']==scene.name and int(r['horizon'])==h and int(r['window'])==k+1
                row=next(r for r in rows if match(r));pr=next(r for r in paths if match(r));dec=next(r for r in dr if match(r))
                plan=Plan();cp=action(previous)
                code=getattr(lib,f'cmdp_plan_h{h}')(C.byref(c),C.byref(cp),catalog,count,C.byref(cs),C.byref(cfg),scene.duration_s/12,12-k,C.byref(plan),None)
                assert code==0,('planner status',fit,scene.name,h,k,code)
                got=[tup(catalog[plan.path[j]]) for j in range(plan.depth)]
                expected=[(x['bitrate_kbps'],x['frame_rate_fps'],x['gop_images'],x['aggregation_records'],modes[x['recovery_mode']])for x in pr['path']]
                assert got==expected,('PATH',fit,scene.name,h,k,got,expected)
                assert plan.transition_evaluations==int(dec['candidate_evaluations'])
                close(plan.discounted_reward,float(dec['discounted_reward']),'discounted_reward')
                pa=ri.ACTIONS[plan.path[0]];n,o,pn,po=transition_check(c,p,catalog[plan.path[0]],pa,cs,scene,cfg,design,scene.duration_s/12)
                for field in ['decoded_images','decoded_bytes','decoded_fps','bitrate_kbps','psnr_y_db','latency_ms','queue_pressure','video_age_ms','pending_images','internal_events']:
                    close(getattr(o,field),float(row[field]),'archive.'+field)
                lib.cmdp_state_free(C.byref(c),None);c,p=n,pn;previous=pa;evals+=plan.transition_evaluations;decisions+=1
            lib.cmdp_state_free(C.byref(c),None)
            runs.append({'fit':fit,'scene':scene.name,'catalog':count,'horizon':h,'evaluations':evals,'decisions':12})
            print('ARCHIVE PASS',fit,count,scene.name,h,evals,flush=True)
result={'status':'pass','transition_cases':transition_cases,'archived_runs':len(runs),'archived_decisions_and_full_paths':decisions,'scalar_comparisons':checks,'maximum_absolute_float_difference':max_error,'tolerance':{'rel':2e-11,'abs':2e-8},'compiler_command':cmd,'scope':'Native host C functional equivalence; not ESP timing, energy, or deployment validation.','runs':runs}
(build/'parity_report.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,indent=2))

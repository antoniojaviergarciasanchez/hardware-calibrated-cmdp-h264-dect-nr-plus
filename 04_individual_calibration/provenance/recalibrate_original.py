"""Independent a1/a2 and joint a0/a1/a2 moment recalibration with frozen closures.
Relative least-squares blocks generalize the original a0 moment identification.
Not a claim of a global numerical minimizer of the event simulator objective.
"""
from pathlib import Path
from dataclasses import asdict,replace
from copy import deepcopy
from math import log2,sqrt
import json,csv,sys,hashlib,shutil
OUT=Path(__file__).resolve().parent
SOURCE=Path('/Users/antonio/Documents/Evaluacion_a1_a2_2026-11-23')
PKG=OUT/'reproducibility'
if not PKG.exists():
 shutil.copytree(SOURCE/'reproducibility',PKG,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
sys.path[:0]=[str(PKG/'src'),str(PKG/'scripts')]
from dect_cmdp import reference_dynamics_fixed_extension as model
from dect_cmdp.io import load_json,read_csv,write_json,write_csv
from run_documented_reference import aggregate
paper=load_json(PKG/'configs/paper_config.json')
design=load_json(PKG/'results/documented_reference_v2/resolved_design.json')
fixed_design=deepcopy(design)
paper['action_space']['frame_rate_fps']=sorted(set(paper['action_space']['frame_rate_fps']+[7,11]))
paper['action_space']['gop_images']=sorted(set(paper['action_space']['gop_images']+[4,5]))
a0=model.baseline_action(paper)
actions={'a0':a0,'a1':replace(a0,bitrate_kbps=150,frame_rate_fps=7,gop_images=4),'a2':replace(a0,bitrate_kbps=250,frame_rate_fps=11,gop_images=5)}
measurements={
'a0':{'static':{'decoded_fps':8.2,'bitrate_kbps':165.5,'psnr_y_db':38.5},'dynamic':{'decoded_fps':8.1,'bitrate_kbps':261.5,'psnr_y_db':32.5}},
'a1':{'static':{'decoded_fps':5.7,'bitrate_kbps':92,'psnr_y_db':37.5,'latency_ms':425.7062},'dynamic':{'decoded_fps':5.6,'bitrate_kbps':148,'psnr_y_db':31.5,'latency_ms':487.1}},
'a2':{'static':{'decoded_fps':9.1,'bitrate_kbps':179,'psnr_y_db':39.9,'latency_ms':453.2934},'dynamic':{'decoded_fps':9.0,'bitrate_kbps':285,'psnr_y_db':33.8,'latency_ms':529.3066}}}
pooled_a0=481.4
durations={'static':60.0,'dynamic':180.0}
protocol={
 'date':'2026-11-24','source':'Latest explicit user-supplied corrected aggregates in current conversation; a0 archived hardware aggregates. No raw measurement files available.',
 'training_sets':{'a1_only':['a1'],'a2_only':['a2'],'joint':['a0','a1','a2'],'a0_control':['a0']},
 'fitted_parameters':'7 shared-across-actions parameters: alpha_static/dynamic, nominal mean encoded size mu_static/dynamic, Q0_static/dynamic, one common nonnegative latency offset.',
 'frozen_closures':design['closure_assumptions'],
 'method':'Separable aggregate moment calibration. Relative least squares with equal weights per normalized observation, not statistical inverse-variance weighting.',
 'equations':{'c_a':'(R/200)*sqrt(10/F)','g_a':'(1+2/G)/(1+2/3)','phi_a':'(8/1000)*F*c_a*g_a','alpha_s':'argmin sum_a [(alpha_s*F_a-f_hw)/f_hw]^2, constrained0<alpha<=1','beta_s':'argmin sum_a [(beta_s*phi_a-B_hw)/B_hw]^2, beta>0','mu_s':'beta_s/alpha_s','Q0_s':'argmin sum_a [(Q0_s+6log2(c_a)-Q_hw)/Q_hw]^2','offset':'After exact event simulation with offset0: max(0,sum_i[(L_hw-service_i)/L_hw^2]/sum_i[1/L_hw^2]).'},
 'latency_observations':'a0 pooled latency once, compared to equal-scene average as in original calibration; a1/a2 per-scene latencies once each. Their pooled means not fitted separately.',
 'scope':'Not a global minimizer of the full discrete-event simulator. Moment equations approximate steady mean rates; final residuals come from actual 12-window event simulations including integer sizes, GOP boundary and pending frames.',
 'held_out':'All actions evaluated after every fit; only actions outside training subset are cross-configuration tests. Joint fit has no held-out actions.',
 'clock':'Previously disclosed fixed-action extension max(10,F) supports F11; no change during an individual trajectory.',
 'metrics':'signed model-minus-measurement; PSNR reported in dB. Relative PSNR normalization only retained for historical J arithmetic; max linear relative error also reported.',
 'historical_2_8':'Archived historical calibration outputs remain separate. a0 control here is current executable moment closure; not recreation of old model trajectory.'}
write_json(OUT/'protocol.json',protocol)
write_json(OUT/'measurements.json',{'actions':{k:asdict(v) for k,v in actions.items()},'measurements':measurements,'a0_only_measured_latency_pooled_ms':pooled_a0,'durations_s':durations})
# Protocol above is written before any fit.
def linear_relative_fit(xs,ys):
 return sum(x/y for x,y in zip(xs,ys))/sum((x/y)**2 for x,y in zip(xs,ys))
def factors(action):
 c=action.bitrate_kbps/200*sqrt(10/action.frame_rate_fps)
 g=(1+2/action.gop_images)/(1+2/3)
 return c,g

def run_fixed(action,scene,run_design):
 state=model.ChainState();outcomes=[]
 for i in range(12):
  state,row=model.transition(state,action,scene,paper,run_design,scene.duration_s/12)
  outcomes.append(row)
 result=aggregate(outcomes)
 result.update(generated_images=sum(x['generated_images'] for x in outcomes),dropped_images=sum(sum(x['drops'].values()) for x in outcomes),pending_images=sum(len(getattr(state,n)) for n in ['source','radio','uart']))
 return result,outcomes

all_predictions=[];all_residuals=[];fit_parameters={};calib_checks=[];summary={};raw=[]
for name,train in protocol['training_sets'].items():
 scenes=[];moment_diagnostics=[]
 for s in ['static','dynamic']:
  alpha=linear_relative_fit([actions[a].frame_rate_fps for a in train],[measurements[a][s]['decoded_fps'] for a in train])
  alpha=min(1.0,max(1e-9,alpha))
  phi=[8/1000*actions[a].frame_rate_fps*factors(actions[a])[0]*factors(actions[a])[1] for a in train]
  beta=linear_relative_fit(phi,[measurements[a][s]['bitrate_kbps'] for a in train])
  mu=beta/alpha
  qualities=[measurements[a][s]['psnr_y_db'] for a in train]
  qs=[q-6*log2(factors(actions[a])[0]) for a,q in zip(train,qualities)]
  q0=sum(q/(target**2) for q,target in zip(qs,qualities))/sum(1/target**2 for target in qualities)
  scenes.append(model.SceneParameters(s,durations[s],alpha,mu,q0))
  moment_diagnostics.append({'scene':s,'beta':beta,'alpha':alpha,'mu':mu,'q0':q0})
 zero=deepcopy(design);zero['execution']['latency_offset_ms']=0
 base={}
 for a in train:
  for scene in scenes:base[a,scene.name]=run_fixed(actions[a],scene,zero)[0]
 latobs=[]
 for a in train:
  if a=='a0':latobs.append(('a0','pooled',pooled_a0,sum(base[a,s]['latency_ms'] for s in durations)/2))
  else:
   for s in durations:latobs.append((a,s,measurements[a][s]['latency_ms'],base[a,s]['latency_ms']))
 offset=max(0,sum((m-p)/m**2 for a,s,m,p in latobs)/sum(1/m**2 for a,s,m,p in latobs))
 fitted=deepcopy(design);fitted['execution']['latency_offset_ms']=offset
 assert fitted['closure_assumptions']==fixed_design['closure_assumptions']
 fit_parameters[name]={'training_actions':train,'scenes':[asdict(s) for s in scenes],'latency_offset_ms':offset,'moment_diagnostics':moment_diagnostics,'latency_fit_observations':[{'action':a,'scene':s,'measured_ms':m,'service_prediction_no_offset_ms':p} for a,s,m,p in latobs]}
 write_json(OUT/f'{name}_parameters.json',fit_parameters[name])
 byaction={}
 for a in actions:
  byaction[a]={}
  for scene in scenes:
   result,outcomes=run_fixed(actions[a],scene,fitted)
   byaction[a][scene.name]=result
   all_predictions.append({'fit':name,'training_actions':'+'.join(train),'evaluated_action':a,'scene':scene.name,'role':'fit' if a in train else 'held_out',**result})
   for i,row in enumerate(outcomes):raw.append({'fit':name,'action':a,'scene':scene.name,'window':i+1,**{k:v for k,v in row.items() if k!='drops'},'drops_json':json.dumps(row['drops'],sort_keys=True)})
   for metric,measured in measurements[a][scene.name].items():
    predicted=result[metric];delta=predicted-measured
    all_residuals.append({'fit':name,'action':a,'scene':scene.name,'role':'fit' if a in train else 'held_out','metric':metric,'measured':measured,'predicted':predicted,'signed_residual':delta,'absolute_relative_percent':100*abs(delta)/measured})
  if a=='a0':
   predicted=sum(byaction[a][s]['latency_ms'] for s in durations)/2
   all_residuals.append({'fit':name,'action':a,'scene':'pooled_equal_scene_weights','role':'fit' if a in train else 'held_out','metric':'latency_ms','measured':pooled_a0,'predicted':predicted,'signed_residual':predicted-pooled_a0,'absolute_relative_percent':100*abs(predicted-pooled_a0)/pooled_a0})
 summary[name]={}
 for a in actions:
  vals=[r for r in all_residuals if r['fit']==name and r['action']==a]
  linear=[r for r in vals if r['metric']!='psnr_y_db']
  worst=max(vals,key=lambda r:r['absolute_relative_percent']);worst_linear=max(linear,key=lambda r:r['absolute_relative_percent'])
  summary[name][a]={'role':'fit' if a in train else 'held_out','max_relative_residual_percent':worst['absolute_relative_percent'],'worst_metric':worst['metric'],'worst_scene':worst['scene'],'max_linear_relative_error_percent':worst_linear['absolute_relative_percent'],'max_psnr_error_db':max(abs(r['signed_residual']) for r in vals if r['metric']=='psnr_y_db'),'sum_squared_normalized_residuals':sum((r['absolute_relative_percent']/100)**2 for r in vals),'observation_count':len(vals)}
 print(name,'offset',offset,'maxima',{a:summary[name][a]['max_relative_residual_percent'] for a in actions},flush=True)
# Original a0 calibration should be recovered without accessing old trajectories in fitting.
orig_scenes=model.identify_aggregate_parameters(read_csv(PKG/'data/hardware/aggregate_measurements.csv'),paper)
for old,new in zip(orig_scenes,fit_parameters['a0_control']['scenes']):
 for field in ['available_image_fraction','decoded_image_mean_bytes','reference_psnr_y_db']:
  assert abs(getattr(old,field)-new[field])<1e-8,(field,getattr(old,field),new[field])
assert abs(fit_parameters['a0_control']['latency_offset_ms']-design['execution']['latency_offset_ms'])<1e-8
write_csv(OUT/'predictions.csv',all_predictions);write_csv(OUT/'residuals.csv',all_residuals);write_csv(OUT/'window_trajectories.csv',raw)
write_json(OUT/'summary.json',summary)
write_json(OUT/'verification.json',{'original_a0_parameter_calibration_recovered':True,'closure_assumptions_identical_all_runs':True,'training_subset_only_used_for_each_fit':True,'shared_scene_params_across_actions':True,'no_model_equations_changed':True,'source_sha256':{str(p.relative_to(PKG)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [PKG/'src/dect_cmdp/reference_dynamics_fixed_extension.py',PKG/'configs/paper_config.json',PKG/'results/documented_reference_v2/resolved_design.json']}})
print('DONE',OUT)

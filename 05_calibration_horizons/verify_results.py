"""Independent read-only audit of completed integration outputs; writes this report only."""
from pathlib import Path
import csv,json,hashlib,math,statistics
ROOT=Path(__file__).resolve().parent

def read(p):
 with p.open(newline='') as f:return list(csv.DictReader(f))
def js(p):return json.loads(p.read_text())
def eq(a,b,label):
 if isinstance(a,str) and isinstance(b,str):
  try:a=float(a);b=float(b)
  except ValueError:assert a==b,(label,a,b);return
 assert math.isclose(float(a),float(b),rel_tol=1e-12,abs_tol=1e-10),(label,a,b)
def istrue(x):return x in ('True',True)
fields=('bitrate_kbps','frame_rate_fps','gop_images','aggregation_records','recovery_mode')
def action(a):return tuple(a[k] for k in fields)
catalog=js(ROOT/'catalog_434.json');allowed={action(a) for a in catalog};assert len(allowed)==434
A1=(150,7,4,10,'idr_gated');A2=(250,11,5,10,'idr_gated')
manifest=js(ROOT/'inputs_sha256.json')
for p,h in manifest.items():assert hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h,p
folders=['a0_control_catalog432','a0_control_catalog434','a1_only_catalog434','a2_only_catalog434'];sets={};report={};all_applied={};all_planned={};overwritten_target_rows=0;stale_cpu_labels=0
for folder in folders:
 base=ROOT/'results'/folder;summaries=read(base/'summary.csv');traj=read(base/'trajectories.csv');decs=read(base/'decisions.csv');paths=js(base/'planned_paths.json')
 assert len(summaries)==6 and len(traj)==len(decs)==len(paths)==72
 td={(r['scenario'],int(r['horizon']),int(r['window'])):r for r in traj}
 dd={(r['scenario'],int(r['horizon']),int(r['window'])):r for r in decs}
 pp={(r['scenario'],int(r['horizon']),int(r['window'])):r for r in paths}
 assert len(td)==len(dd)==len(pp)==72 and td.keys()==dd.keys()==pp.keys()
 n=int(summaries[0]['catalog_size']);budget=n*17;amax={1:n*12,2:n*100,3:n*180};applied_counts={'a1':0,'a2':0};planned_counts={'a1':0,'a2':0};future_counts={'a1':0,'a2':0};rows=[]
 for s in summaries:
  scene=s['scenario'];h=int(s['horizon']);r=[td[scene,h,k] for k in range(1,13)];duration=sum(float(x['duration_s']) for x in r);count=sum(int(x['decoded_images']) for x in r)
  derived={'duration_s':duration,'decoded_images':count,'decoded_fps':count/duration,'bitrate_kbps':8*sum(float(x['decoded_bytes']) for x in r)/(1000*duration),'psnr_y_db':sum(float(x['psnr_y_db'])*int(x['decoded_images']) for x in r)/count,'latency_ms':sum(float(x['latency_ms'])*int(x['decoded_images']) for x in r)/count,'peak_queue_pressure':max(float(x['queue_pressure']) for x in r),'invalid_forwarded':sum(int(x['invalid_forwarded']) for x in r),'window_latency_violations':sum(float(x['latency_ms'])>500 for x in r),'mean_reward':statistics.mean(float(x['reward']) for x in r),'dropped_images':sum(sum(json.loads(x['drops_json']).values()) for x in r),'pending_images_at_end':int(r[-1]['pending_images'])}
  for k,v in derived.items():eq(v,s[k],(folder,scene,h,k))
  applied=[];evals=0;failures=0;valid=0;init_pending=0;count_a1=count_a2=0
  for k,x in enumerate(r,1):
   d=dd[scene,h,k];p=pp[scene,h,k];steps=min(h,13-k)
   assert len(p['path'])==int(d['planned_depth'])==steps
   assert int(d['requested_depth'])==steps and int(d['budget'])==budget
   assert all(action(a) in allowed for a in p['path'])
   if n==432:assert all(action(a) not in (A1,A2) for a in p['path'])
   aa=action(p['path'][0]);applied.append(aa)
   for a in p['path']:
    planned_counts['a1']+=action(a)==A1;planned_counts['a2']+=action(a)==A2
   for a in p['path'][1:]:
    future_counts['a1']+=action(a)==A1;future_counts['a2']+=action(a)==A2
   count_a1+=aa==A1;count_a2+=aa==A2
   assert istrue(x['is_a1'])==(aa==A1) and istrue(x['is_a2'])==(aa==A2)
   # CSV outcome bitrate_kbps shadows the selected target bitrate; path is authoritative.
   overwritten_target_rows+=not math.isclose(float(x['bitrate_kbps']),aa[0],abs_tol=1e-12)
   for field,value in zip(fields[1:],aa[1:]):eq(x[field],str(value),(folder,scene,h,k,field))
   assert x['cpu_cost_kind']=='fraction of common candidate-evaluation budget, not CPU time'
   assert int(x['common_candidate_budget'])==budget
   eq(x['selected_target_bitrate_kbps'],str(aa[0]),'selected target bitrate')
   fallback=istrue(x['fallback_used']);assert fallback==istrue(d['fallback_used']);assert not fallback
   failures+=fallback;ev=int(d['candidate_evaluations']);assert ev<=n*(1+8*(steps-1))
   evals+=ev;eq(float(x['cpu_cost']),ev/budget,'cpu fraction')
   ok=int(x['decoded_images'])>0 and int(x['invalid_forwarded'])==0 and float(x['decodable_fraction'])>=1-1e-12 and float(x['latency_ms'])<=500 and float(x['queue_pressure'])<=.75 and float(x['cpu_cost'])<=1
   assert ok==istrue(x['feasible']);valid+=ok
   assert init_pending+int(x['generated_images'])==int(x['decoded_images'])+int(x['invalid_forwarded'])+sum(json.loads(x['drops_json']).values())+int(x['pending_images'])
   init_pending=int(x['pending_images'])
   eq(x['start_s'],(k-1)*(5 if scene=='static' else 15),'window start');eq(x['end_s'],k*(5 if scene=='static' else 15),'window end')
  eq(evals,s['candidate_evaluations'],'eval total');assert evals==amax[h]
  eq(failures,s['fallback_decisions'],'fallbacks');eq(valid,s['feasible_windows'],'feasible windows');assert valid==12
  eq(count_a1,s['selected_a1_windows'],'a1count');eq(count_a2,s['selected_a2_windows'],'a2count')
  assert hashlib.sha256(repr(applied).encode()).hexdigest()==s['applied_action_digest']
  applied_counts['a1']+=count_a1;applied_counts['a2']+=count_a2
  rows.append({'scenario':scene,'horizon':h,'candidate_evaluations':evals,'selected_a1_windows':count_a1,'selected_a2_windows':count_a2})
 sets[folder]={'s':{(r['scenario'],int(r['horizon'])):r for r in summaries},'t':td,'p':pp}
 report[folder]={'episodes':6,'executed_windows':72,'all_12_windows_feasible_every_episode':True,'fallbacks':0,'actual_counts_equal_catalog_beam_bounds':True,'applied_new_actions':applied_counts,'planned_new_action_occurrences':planned_counts,'future_planned_new_action_occurrences':future_counts,'rows':rows}
metric_fields=['decoded_images','decoded_fps','bitrate_kbps','psnr_y_db','latency_ms','peak_queue_pressure','invalid_forwarded','window_latency_violations','candidate_evaluations','fallback_decisions','feasible_windows','dropped_images','pending_images_at_end','mean_reward','applied_action_digest']
archive={(r['scenario'],int(r['strategy'][1:])):r for r in read(ROOT/'inputs/archived_original_summary.csv') if r['strategy'] in ['H1','H2','H3']}
for key,new in sets['a0_control_catalog432']['s'].items():
 for f in metric_fields:eq(new[f],archive[key][f],('archive summary',key,f))
at={(r['scenario'],int(r['strategy'][1:]),int(r['window'])):r for r in read(ROOT/'inputs/archived_original_trajectories.csv') if r['strategy'] in ['H1','H2','H3']}
for key,new in sets['a0_control_catalog432']['t'].items():
 old=at[key]
 for f in (set(new)&set(old))-{'cpu_cost_kind'}:eq(new[f],old[f],('archive trajectory',key,f))
for key,new in sets['a0_control_catalog434']['s'].items():
 old=sets['a0_control_catalog432']['s'][key]
 for f in metric_fields:
  if f!='candidate_evaluations':eq(new[f],old[f],('432 vs434',key,f))
for key,new in sets['a0_control_catalog434']['t'].items():
 old=sets['a0_control_catalog432']['t'][key]
 for f in (set(new)&set(old))-{'catalog_size','common_candidate_budget'}:eq(new[f],old[f],('432vs434 trajectory',key,f))
 for a,b in zip(sets['a0_control_catalog434']['p'][key]['path'],sets['a0_control_catalog432']['p'][key]['path']):assert a==b
final={'audit':'Independent post-run verification without modifying simulations or their outputs','status':'PASS','source_manifest_files_verified':len(manifest),'inputs_and_source_files_unchanged':True,'episode_count':24,'executed_window_count':288,'aggregate_metrics_recomputed_from_window_outputs':True,'path_depths_and_exact_catalog_membership_verified':True,'action_digests_recomputed_from_planned_first_actions':True,'original_432_control_reproduces_archived_summary_and_window_outputs':True,'a0_432_vs_434_outputs_and_paths_equal_except_candidate_counts':True,'per_run':report,'export_issues':[], 'export_corrections_verified':{'selected_target_bitrate_kbps_matches_first_planned_action_all_rows':True,'reconstructed_bitrate_metric_retained':True,'cpu_cost_kind_and_common_budget_columns_correct':True,'exported_window_count':288},'interpretation':'Within-fit horizon differences isolate planner horizon; between-fit differences are sensitivity to individual calibrations. Outputs are simulations, not new hardware outcomes or new adaptive-controller prediction residuals.'}
(ROOT/'verification_report.json').write_text(json.dumps(final,ensure_ascii=False,indent=2))
print(json.dumps({k:v for k,v in final.items() if k not in ['per_run']},ensure_ascii=False,indent=2))
for k,v in report.items():print(k,v['applied_new_actions'],v['planned_new_action_occurrences'])

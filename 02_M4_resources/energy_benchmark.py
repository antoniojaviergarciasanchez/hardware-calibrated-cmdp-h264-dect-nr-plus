import pathlib,sys,argparse,json,time,statistics
from energy_counter import read
ROOT=(pathlib.Path(__file__).resolve().parent/'reproducibility')
sys.path.insert(0,str(ROOT/'scripts'))
import run_reviewer2_comparisons as original
p=argparse.ArgumentParser();p.add_argument('--scene');p.add_argument('--horizon',type=int);p.add_argument('--output',type=pathlib.Path);a=p.parse_args()
original.fixed_references=lambda baseline:{}
identify=original.identify_aggregate_parameters
original.identify_aggregate_parameters=lambda *args:[s for s in identify(*args) if s.name==a.scene]
planner=original.plan_beam;records=[]
def measured(*args,**kwargs):
 # Yield before reads so scheduler accounting can catch up. No sleep in measured planner.
 time.sleep(0.001);before=read();start=time.perf_counter()
 result=planner(*args,**kwargs)
 elapsed=time.perf_counter()-start;time.sleep(0.001);after=read()
 assert after>=before
 records.append({'window':len(records)+1,'before_energy_nj':before,'after_energy_nj':after,'estimated_cpu_energy_J':(after-before)/1e9,'planner_wall_s':elapsed})
 return result
original.plan_beam=measured
original.run(argparse.Namespace(output_dir=a.output,width=8,horizons=[a.horizon]))
assert len(records)==12 and all(r['estimated_cpu_energy_J']>0 for r in records)
(a.output/'energy_measurement.json').write_text(json.dumps({'scene':a.scene,'horizon':a.horizon,'runs':1,'decisions':records,'median_estimated_cpu_energy_J':statistics.median(r['estimated_cpu_energy_J'] for r in records),'sum_estimated_cpu_energy_J':sum(r['estimated_cpu_energy_J'] for r in records),'scope':'OS-attributed CPU energy estimate from process ri_energy_nj deltas around planner call, including counter boundary overhead and 1 ms post-call scheduler yield; not whole-machine electricity, not direct power-meter measurement; no idle baseline subtraction','counter':'proc_pid_rusage RUSAGE_INFO_V6 ri_energy_nj; nJ divided by 1e9'},indent=2))

import sys, pathlib, argparse, resource, time, json, platform, subprocess, hashlib
ROOT=(pathlib.Path(__file__).resolve().parent/'reproducibility')
sys.path.insert(0,str(ROOT/'scripts'))
import run_reviewer2_comparisons as original
p=argparse.ArgumentParser();p.add_argument('--scene');p.add_argument('--horizon',type=int);p.add_argument('--output',type=pathlib.Path);p.add_argument('--repeat',type=int);a=p.parse_args()
original.fixed_references=lambda baseline: {}
identify=original.identify_aggregate_parameters
original.identify_aggregate_parameters=lambda *args: [s for s in identify(*args) if s.name==a.scene]
before=resource.getrusage(resource.RUSAGE_SELF);start=time.perf_counter()
original.run(argparse.Namespace(output_dir=a.output,width=8,horizons=[a.horizon]))
after=resource.getrusage(resource.RUSAGE_SELF)
metadata={'scene':a.scene,'horizon':a.horizon,'repeat':a.repeat,'wall_process_work_s':time.perf_counter()-start,'cpu_user_s':after.ru_utime-before.ru_utime,'cpu_system_s':after.ru_stime-before.ru_stime,'peak_rss_bytes':after.ru_maxrss,'peak_rss_MiB':after.ru_maxrss/(1024**2),'rss_scope':'macOS ru_maxrss process lifetime high-water resident set, includes Python, imports, input loading, planning, execution, retained output rows and export; not incremental planner memory','python':sys.version,'platform':platform.platform(),'cpu':subprocess.check_output(['/usr/sbin/sysctl','-n','machdep.cpu.brand_string'],text=True).strip(),'energy_joules':None,'energy_status':'Not measured; powermetrics requires administrator privileges unavailable in this session.'}
(a.output/'resource_measurement.json').write_text(json.dumps(metadata,indent=2))

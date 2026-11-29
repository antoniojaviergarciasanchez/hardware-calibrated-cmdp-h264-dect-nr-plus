"""Summarize guest measurements. Conditional energy is not electrical measurement."""
from pathlib import Path
import csv, json, math, statistics

ROOT = Path(__file__).resolve().parents[1]

def quantile(values, p):
    x=sorted(values);r=p*(len(x)-1);i=int(r);j=min(i+1,len(x)-1)
    return x[i]+(r-i)*(x[j]-x[i])

def read_log(path):
    rows={};headers={};meta=None;done=False
    for line in path.read_text().splitlines():
        fields=next(csv.reader([line]));tag=fields[0] if fields else ''
        if tag=='ERROR':raise ValueError(line)
        if tag=='META':meta=dict(zip(fields[1::2],fields[2::2]))
        elif tag.endswith('_HEADER'):headers[tag[:-7]]=fields[1:]
        elif tag in headers:
            assert len(fields[1:])==len(headers[tag]), (path,tag)
            rows.setdefault(tag,[]).append(dict(zip(headers[tag],fields[1:])))
        elif tag=='SIM_DONE':done=True
    assert meta is not None and done, f'Incomplete log {path}'
    assert len(rows['DECISION'])==len(rows['SIM_CPU'])==12
    assert len(rows['SUMMARY'])==len(rows['SIM_CPU_SUMMARY'])==1
    return meta,rows

def analyze():
    output=[];detail=[]
    for scene in (0,1):
        for h in (1,2,3):
            name=f'{"static" if scene==0 else "dynamic"}_H{h}'
            meta,rows=read_log(ROOT/'logs'/f'{name}_serial.txt')
            assert meta['calibration']=='0' and meta['catalog']=='432' and meta['cpu_config_mhz']=='360'
            decisions={int(r['step']):r for r in rows['DECISION']}
            cpus={int(r['step']):r for r in rows['SIM_CPU']}
            assert set(decisions)==set(cpus)==set(range(12))
            times=[];cpu=[];scopes=[]
            for step in range(12):
                d,c=decisions[step],cpus[step]
                assert int(d['scene'])==scene and int(d['horizon'])==h
                assert int(c['scene'])==scene and int(c['horizon'])==h
                assert d['planner_status']=='0' and d['fallback']=='0'
                t=float(d['planner_ms']);u=int(c['task_cpu_us'])/1000
                elapsed=int(c['measurement_elapsed_us'])/1000
                assert int(c['task_counter_end_us'])-int(c['task_counter_start_us'])==int(c['task_cpu_us'])
                assert int(c['planner_end_us'])-int(c['planner_start_us'])==round(t*1000)
                assert 0<u<=elapsed and t<=elapsed
                times.append(t);cpu.append(u);scopes.append(elapsed)
                detail.append({'scene':name.split('_')[0],'horizon':h,'decision':step+1,
                    'guest_planner_ms':t,'guest_task_cpu_ms':u,'guest_measurement_elapsed_ms':elapsed,
                    'task_one_core_pct':100*u/elapsed,'candidate_evaluations':int(d['evaluations']),
                    'peak_requested_in_call_bytes':int(d['peak_requested_in_call_bytes']),
                    'energy_0_2310W_J':t*.0002310,'energy_0_3036W_J':t*.0003036,
                    'energy_0_4059W_J':t*.0004059})
            summary=rows['SUMMARY'][0];cpu_summary=rows['SIM_CPU_SUMMARY'][0]
            assert int(summary['completed_decisions'])==12 and int(summary['status'])==0
            assert int(summary['allocation_failures'])==0
            assert abs(sum(times)-float(summary['sum_planner_ms']))<1e-5
            assert abs(sum(cpu)*1000-int(cpu_summary['sum_task_cpu_us']))<1e-5
            median=statistics.median(times);period_s=5 if scene==0 else 15
            result={'scene':name.split('_')[0],'horizon':h,'decisions':12,
                'median_guest_planner_ms':median,'min_guest_planner_ms':min(times),
                'max_guest_planner_ms':max(times),'p95_guest_planner_ms':quantile(times,.95),
                'mean_guest_planner_ms':statistics.mean(times),
                'median_guest_task_cpu_ms':statistics.median(cpu),'mean_guest_task_cpu_ms':statistics.mean(cpu),
                'task_cpu_pct_of_one_core_during_measurement':100*sum(cpu)/sum(scopes),
                'task_share_of_two_core_capacity_pct':50*sum(cpu)/sum(scopes),
                'assumed_decision_period_s':period_s,
                'equivalent_mean_one_core_demand_pct_if_periodic':100*statistics.mean(cpu)/(period_s*1000),
                'sum_candidate_evaluations':sum(int(r['evaluations']) for r in decisions.values()),
                'max_requested_model_planner_bytes':int(summary['run_peak_requested_bytes']),
                'median_energy_chip_reference_0_2310W_J':median*.0002310,
                'median_energy_chip_reference_0_3036W_J':median*.0003036,
                'median_energy_chip_reference_0_4059W_J':median*.0004059,
                'sum_energy_chip_reference_0_3036W_J':sum(times)*.0003036}
            output.append(result)
    for filename,data in [('summary.csv',output),('decisions.csv',detail)]:
        with (ROOT/'results'/filename).open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(data[0]));writer.writeheader();writer.writerows(data)
    report={'scope':'Virtual ESP32-P4 guest execution only; not measured physical processing time or electrical energy.',
        'protocol':{'calibration':'a0','catalog':432,'beam_width':8,'windows':12,
                    'independent_virtual_boots':6,'repetitions_per_case':1,'clock_MHz':360,'psram_MB':32},
        'cpu_scope':'Main-task scheduler attribution on one HP core, including interrupt time charged to that task; excludes blocked cooperative yields. Wider counter measurement interval includes boundary overhead.',
        'energy_scope':'Separate constant-power chip reference scenarios; not confidence bounds, guaranteed maxima, marginal planner energy, or complete drone platform energy.',
        'power_scenarios_W':[.2310,.3036,.4059],
        'power_source':'https://documentation.espressif.com/esp32-p4-chip-revision-v1.3_datasheet_en.pdf',
        'voltage_assumption_V':3.3,'rows':output}
    (ROOT/'results/summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(output,indent=2))

if __name__=='__main__':analyze()

"""Read-only numerical checks for the packaged, archived scientific evidence."""
from pathlib import Path
import csv,json,math,hashlib,zipfile
ROOT=Path(__file__).resolve().parent
def rows(p):
    with p.open(newline='') as f:return list(csv.DictReader(f))
def close(a,b):assert math.isclose(float(a),float(b),rel_tol=1e-12,abs_tol=1e-10),(a,b)
val=ROOT/'03_fixed_action_validation'
data=rows(val/'residuals.csv');measured=json.loads((val/'measurements.json').read_text())['measurements']
for r in data:
    m=float(r['measured']);p=float(r['model']);close(m,measured[r['action']][r['scenario']][r['metric']])
    close(p-m,r['signed_residual']);close(100*abs(p-m)/m,r['absolute_relative_residual_percent'])
for action,expected in [('a1',1.8831162591207602),('a2',1.5883798882681541)]:
    close(max(float(r['absolute_relative_residual_percent']) for r in data if r['action']==action and r['metric']!='psnr_y_db'),expected)
cal=ROOT/'04_individual_calibration/archived'
data=rows(cal/'residuals.csv')
for r in data:
    m=float(r['measured']);p=float(r['predicted']);close(p-m,r['signed_residual']);close(100*abs(p-m)/m,r['absolute_relative_percent'])
for fit,action,expected in [('a1_only','a1',.5290980894560775),('a2_only','a2',.2073878175623575)]:
    close(max(float(r['absolute_relative_percent']) for r in data if r['fit']==fit and r['action']==action and r['metric']!='psnr_y_db'),expected)
integration=ROOT/'05_calibration_horizons'
for p,h in json.loads((integration/'inputs_sha256.json').read_text()).items():assert hashlib.sha256((integration/p).read_bytes()).hexdigest()==h,p
for folder in ['a0_control_catalog434','a1_only_catalog434','a2_only_catalog434']:
    data=rows(integration/'results'/folder/'summary.csv');assert len(data)==6
    for r in data:
        h=int(r['horizon']);assert int(r['candidate_evaluations'])=={1:5208,2:43400,3:78120}[h]
        assert int(r['feasible_windows'])==12 and int(r['fallback_decisions'])==0
        assert int(r['selected_a1_windows'])==int(r['selected_a2_windows'])==0
for z in (ROOT/'provenance_archives').glob('*.zip'):
    with zipfile.ZipFile(z) as f:assert f.testzip() is None
print('PASS: fixed-action residual arithmetic, individual fits, integration inputs/counts, and archive integrity.')

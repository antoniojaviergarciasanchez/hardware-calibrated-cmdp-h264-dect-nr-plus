from pathlib import Path
import csv,json,hashlib
OUT=Path(__file__).resolve().parent;BASE=OUT.parent
measured=json.loads((BASE/'Comparacion_datos_de_este_chat/mediciones.json').read_text())['measurements']
# a1 uses the explicit values retained in this conversation; a2 uses definitive correction.
measured['a2']={'static':{'decoded_fps':9.1,'psnr_y_db':39.9,'latency_ms':453.2934},'dynamic':{'decoded_fps':9.0,'psnr_y_db':33.8,'latency_ms':529.3066}}
# User correction: a1 dynamic delivered rate 5.2 -> 5.6; not independently verified against raw logs.
measured['a1']['dynamic']['decoded_fps']=5.6
# Latest explicit user corrections; predictions remain frozen.
measured['a1']['static']['decoded_fps']=5.7
measured['a1']['dynamic']['decoded_fps']=5.6
measured['a1']['dynamic']['latency_ms']=487.1
for action,vals in {'a1':(92,148),'a2':(179,285)}.items():
 for scene,val in zip(['static','dynamic'],vals):measured[action][scene]['bitrate_kbps']=val
pred={}
for r in csv.DictReader((BASE/'model_summary.csv').open()):
 if r['mode']=='fixed_action_clock_extension' and r['action']=='a1':pred['a1',r['scenario']]=r
for r in csv.DictReader((BASE/'a2_definitiva_R250_F11_G5/predictions.csv').open()):pred['a2',r['scenario']]=r
rows=[];summary={}
for action in ['a1','a2']:
 for scene in ['static','dynamic']:
  for metric in ['decoded_fps','bitrate_kbps','psnr_y_db','latency_ms']:
   m=measured[action][scene][metric];v=float(pred[action,scene][metric]);delta=v-m
   rows.append({'action':action,'scenario':scene,'metric':metric,'measured':m,'model':v,'signed_residual':delta,'signed_relative_residual_percent':100*delta/m,'absolute_relative_residual_percent':100*abs(delta)/m,'interpretation':'PSNR relative normalization is arithmetic over dB values, not physical percentage quality error' if metric=='psnr_y_db' else 'linear metric'})
 sub=[r for r in rows if r['action']==action]
 worst=max(sub,key=lambda r:r['absolute_relative_residual_percent'])
 worst_b=max((r for r in sub if r['metric']=='bitrate_kbps'),key=lambda r:r['absolute_relative_residual_percent'])
 summary[action]={'max_absolute_relative_residual_percent':worst['absolute_relative_residual_percent'],'worst_metric':worst['metric'],'worst_scenario':worst['scenario'],'max_bitrate_relative_error_percent':worst_b['absolute_relative_residual_percent'],'sum_squared_relative_residuals':sum((r['signed_relative_residual_percent']/100)**2 for r in sub),'number_of_scene_metric_comparisons':len(sub)}
with (OUT/'residuals.csv').open('w') as f:
 w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
(OUT/'measurements.json').write_text(json.dumps({'date':'2026-11-24','source':'Values explicitly supplied by user in this conversation, including definitive a2F11, latest measured bitrates, and explicit a1 corrections: static FPS5.7, dynamic FPS5.6, dynamic latency487.1 ms. Correction supplied by user; raw measurement logs not inspected. Another local a1 revision is not used.','actions':{'a1':[150,7,4,10,'idr_gated'],'a2':[250,11,5,10,'idr_gated']},'measurements':measured},indent=2))
summary['overall_max_percent']=max(r['absolute_relative_residual_percent'] for r in rows)
summary['scope']='Off-calibration validation: predictions and calibration parameters unchanged. Max relative residual uses all four metrics and both scenes; percentage PSNR is only the historical arithmetic convention; report PSNR primarily in dB. No pooled latency duplicated.'
summary['source_prediction_sha256']={str(p.relative_to(BASE)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [BASE/'model_summary.csv',BASE/'a2_definitiva_R250_F11_G5/predictions.csv']}
(OUT/'summary.json').write_text(json.dumps(summary,indent=2))
for r in rows:
 if r['metric']=='bitrate_kbps':print(r)
print(json.dumps(summary,indent=2))
lines=['RESIDUOS CON BITRATE MEDIDO','24 noviembre 2026','', 'Modelo de version4 con parámetros de a0 fijos; a1=(150,7,4,10,IDR gated), a2 definitivo=(250,11,5,10,IDR gated). No se ha recalibrado ni modificado la carta o el manuscrito.', 'Definición: r=(modelo-medido)/medido; e_max=max(abs(r))*100.','a1 conserva las medidas explícitas de esta conversación: 5.7/5.6 imágenes/s y37.5/31.5 dB; a2 definitivo:9.1/9.0 y39.9/33.8 dB. Latencias a1 corregidas:425.7062/487.1 ms; a2:453.2934/529.3066 ms; nuevos bitrates: a1=92/148, a2=179/285 kbit/s.', '']
for r in rows:
 lines.append(f"{r['action']} {r['scenario']} {r['metric']}: medido {r['measured']:.6f}, modelo {r['model']:.6f}, diferencia {r['signed_residual']:+.6f}, residuo relativo absoluto {r['absolute_relative_residual_percent']:.6f}%")
lines+=['','PSNR: el porcentaje anterior es solo normalización aritmética de dB, no porcentaje físico de calidad.','Resumen por acción:']
for a in ['a1','a2']:lines.append(f"{a}: error máximo {summary[a]['max_absolute_relative_residual_percent']:.6f}% en {summary[a]['worst_metric']} ({summary[a]['worst_scenario']}); máximo de bitrate {summary[a]['max_bitrate_relative_error_percent']:.6f}%.")
lines+=['El máximo global de estas comparaciones es '+str(summary['overall_max_percent'])+'%. No sustituye al 2.8% histórico del ajuste a0; mide la discrepancia fuera de ese punto con los parámetros conservados.','Reproducir: python3 calculate_residuals.py.']
(OUT/'Resultados.txt').write_text('\n'.join(lines)+'\n')

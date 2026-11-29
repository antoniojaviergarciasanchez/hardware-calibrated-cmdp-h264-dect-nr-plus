import pathlib,subprocess,sys
ROOT=pathlib.Path(__file__).resolve().parent
out=ROOT/'new_measurements';out.mkdir(exist_ok=False)
for repeat in range(1,4):
 for scene in ['static','dynamic']:
  for h in ([1,2,3] if repeat%2 else [3,2,1]):
   subprocess.run([sys.executable,str(ROOT/'benchmark.py'),'--scene',scene,'--horizon',str(h),'--repeat',str(repeat),'--output',str(out/f'{scene}_H{h}_r{repeat}')],check=True)
for scene in ['static','dynamic']:
 for h in [1,2,3]:
  subprocess.run([sys.executable,str(ROOT/'energy_benchmark.py'),'--scene',scene,'--horizon',str(h),'--output',str(out/f'energy_{scene}_H{h}')],check=True)

"""Create a new reviewable delivery, never overwrite an existing iteration."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib, json, shutil, zipfile

ROOT=Path(__file__).resolve().parents[1]
BASE=Path('/Users/antonio/Library/Mobile Documents/com~apple~CloudDocs/Sincronizacion/Investigaciones Ultimas/OJ-COMS/REVISION DEFINITIVA')
DEST=BASE/ROOT.name
ARCHIVE=BASE/(ROOT.name+'.zip')
assert json.loads((ROOT/'results/action_parity.json').read_text())['status']=='pass'
assert len(json.loads((ROOT/'results/summary.json').read_text())['rows'])==6
assert all(r['completed'] for r in json.loads((ROOT/'results/execution_manifest.json').read_text())['runs'])
assert (ROOT/'results/INFORME_ES.txt').is_file()
assert BASE.is_dir() and not DEST.exists() and not ARCHIVE.exists()

selected=[]
top={'src','include','tests','reference','examples','scripts','results','logs','images'}
for p in ROOT.rglob('*'):
    if not p.is_file():continue
    rel=p.relative_to(ROOT)
    if rel.parts[0] not in top and str(rel) not in {'CMakeLists.txt','README_ES.txt','CPU_INSTRUMENTATION.md','vendor/install.sh','vendor/LICENSE-esp-emulator'}:continue
    if any(x.startswith('.') or x=='__pycache__' or x.startswith('build-') for x in rel.parts):continue
    if p.suffix in {'.pyc','.dylib','.so','.o','.obj'}:continue
    if rel.parts[0]=='examples' and p.name in {'sdkconfig','sdkconfig.old'}:continue
    if rel.parts[0] in {'logs','images'} and p.name.startswith('probe'):continue
    selected.append((p,rel))

DEST.mkdir()
for source,rel in selected:
    target=DEST/rel;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
manifest={'package':ROOT.name,'created_utc':datetime.now(timezone.utc).isoformat(),
    'scope':'Functional ESP32-P4 emulation and explicitly conditional power-times-guest-time scenarios; not hardware measurements.',
    'files':{str(rel):hashlib.sha256((DEST/rel).read_bytes()).hexdigest() for _,rel in sorted(selected,key=lambda p:str(p[1]))}}
(DEST/'SHA256_MANIFEST.json').write_text(json.dumps(manifest,indent=2)+'\n')
with zipfile.ZipFile(ARCHIVE,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for p in sorted(DEST.rglob('*')):
        if p.is_file():z.write(p,p.relative_to(BASE))
with zipfile.ZipFile(ARCHIVE) as z:assert z.testzip() is None
for rel,expected in manifest['files'].items():assert hashlib.sha256((DEST/rel).read_bytes()).hexdigest()==expected
print(json.dumps({'directory':str(DEST),'zip':str(ARCHIVE),'files':len(selected)+1,
    'zip_bytes':ARCHIVE.stat().st_size,'sha256':hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()},indent=2))

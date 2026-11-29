"""Execute six independent virtual P4 boots; host elapsed time is diagnostic only."""
from pathlib import Path
import concurrent.futures, hashlib, json, os, shutil, subprocess, time

ROOT = Path(__file__).resolve().parents[1]
EMU = ROOT/'vendor/bin/esp-emu'
ROM = Path(os.environ.get('ESP_P4_ROM','/Users/antonio/.espressif/tools/esp-rom-elfs/20241011/esp32p4_rev0_rom.elf'))
ELF = ROOT/'images/cmdp_planner_benchmark.elf'
if not ELF.exists():
    ELF = ROOT/'examples/esp_idf/build-sim/cmdp_planner_benchmark.elf'
FLASH = ROOT/'images/simulation_flash.bin'
BASE_EFUSE = ROOT/'images/initial_1p0.efuse'

def run(scene, horizon):
    name = f'{"static" if scene==0 else "dynamic"}_H{horizon}'
    efuse = ROOT/'images'/f'{name}.efuse'
    shutil.copy2(BASE_EFUSE, efuse)
    command = [str(EMU),'--chip','esp32p4','--firmware',str(FLASH),
        '--rom',str(ROM),'--efuse',str(efuse),'--psram-size','32M',
        '--elf',str(ELF),'--timeout','1800s','--exit-on','SIM_DONE',
        '--inject',f'{scene} {horizon}\\n','--inject-on','SIM_READY',
        '--net','user,net=10.0.2.0/24','--log-file',str(ROOT/'logs'/f'{name}_emulator.log')]
    env = os.environ.copy();env['ESP_EMU_DISABLE_AUTOUPDATES']='1'
    start = time.perf_counter()
    with (ROOT/'logs'/f'{name}_serial.txt').open('w') as out, (ROOT/'logs'/f'{name}_stderr.txt').open('w') as err:
        process = subprocess.run(command,cwd=ROOT,env=env,stdout=out,stderr=err)
    serial = (ROOT/'logs'/f'{name}_serial.txt').read_text()
    result = {'scene':scene,'horizon':horizon,'returncode':process.returncode,
        'completed':process.returncode==0 and 'SIM_DONE' in serial,
        'host_wall_seconds_diagnostic_only':time.perf_counter()-start,'command':command}
    (ROOT/'results'/f'{name}_run.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='command'}),flush=True)
    return result

if __name__=='__main__':
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures=[pool.submit(run,s,h) for s in (0,1) for h in (1,2,3)]
        results=[f.result() for f in concurrent.futures.as_completed(futures)]
    assert all(r['completed'] for r in results), 'Incomplete emulator run; inspect logs'
    (ROOT/'results/execution_manifest.json').write_text(json.dumps({
        'emulator':subprocess.check_output([str(EMU),'--version'],text=True).strip(),
        'emulator_sha256':hashlib.sha256(EMU.read_bytes()).hexdigest(),
        'elf_sha256':hashlib.sha256(ELF.read_bytes()).hexdigest(),
        'rom_sha256':hashlib.sha256(ROM.read_bytes()).hexdigest(),
        'firmware_sha256':hashlib.sha256(FLASH.read_bytes()).hexdigest(),
        'runs':results},indent=2)+'\n')

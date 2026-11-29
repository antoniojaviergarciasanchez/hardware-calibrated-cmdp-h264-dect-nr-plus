"""Build this simulation harness using the installed ESP-IDF toolchain. Never flashes."""
from pathlib import Path
import json, os, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
IDF = Path(os.environ.get('IDF_PATH', '/Users/antonio/esp/esp-idf'))
ENV = Path(os.environ.get('IDF_PYTHON_ENV_PATH', '/Users/antonio/.espressif/python_env/idf6.1_py3.11_env'))
TOOLS = Path(os.environ.get('IDF_TOOLS_PATH', '/Users/antonio/Documents/ESP32_CMDP_C_v1/.idf-tools'))
compiler = TOOLS / 'tools/riscv32-esp-elf/esp-15.2.0_20251204/riscv32-esp-elf/bin'
env = os.environ.copy()
env.update(IDF_PATH=str(IDF), IDF_PYTHON_ENV_PATH=str(ENV), IDF_TOOLS_PATH=str(TOOLS))
env['PATH'] = str(compiler) + os.pathsep + str(ENV/'bin') + os.pathsep + env['PATH']
env.setdefault('ESP_ROM_ELF_DIR', '/Users/antonio/.espressif/tools/esp-rom-elfs/20241011')
project = ROOT/'examples/esp_idf'
build = project/'build-sim'
args = ['set-target','esp32p4','build','size'] if not build.exists() else ['reconfigure','build','size']
cmd = [str(ENV/'bin/python'), str(IDF/'tools/idf.py'), '-B', str(build), *args]
(ROOT/'logs').mkdir(exist_ok=True)
with (ROOT/'logs/build.log').open('w') as log:
    subprocess.run(cmd, cwd=project, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
subprocess.run([str(ENV/'bin/python'), '-m','esptool','--chip','esp32p4','merge-bin',
    '-o',str(ROOT/'images/simulation_flash.bin'),'--flash-mode','dio','--flash-freq','80m',
    '--flash-size','2MB','0x2000','bootloader/bootloader.bin','0x8000',
    'partition_table/partition-table.bin','0x10000','cmdp_planner_benchmark.bin'],cwd=build,check=True)
shutil.copy2(build/'cmdp_planner_benchmark.elf', ROOT/'images/cmdp_planner_benchmark.elf')
print(json.dumps({'status':'built','build':str(build),'flash_image':str(ROOT/'images/simulation_flash.bin')}))

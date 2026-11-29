"""Package the local reference addition without environments or bytecode."""

from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = Path('/Users/antonio/Documents/output/CMDP_Executable_Reference_2026-10-21.zip')
EXCLUDED = {'.git', '.venv', '__pycache__', 'external', '.DS_Store'}

OUT.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(OUT, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
    for path in sorted(ROOT.rglob('*')):
        relative = path.relative_to(ROOT)
        if path.is_file() and not any(part in EXCLUDED for part in relative.parts) and path.suffix != '.pyc':
            archive.write(path, Path('cmdp_executable_reference') / relative)
with zipfile.ZipFile(OUT) as archive:
    assert archive.testzip() is None
    print(OUT)
    print(len(archive.namelist()), 'files;', OUT.stat().st_size, 'bytes')

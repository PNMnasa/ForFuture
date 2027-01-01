# PyInstaller spec (onedir, two executables). Build from the repo root:
#   pyinstaller packaging/keysound.spec --noconfirm
# Produces dist/keysound/ containing both endpoints:
#   keysound.exe          - the Studio client (dova/client/main.py)
#   keysound-manager.exe  - Dova-Manager account tool (dova/manager/main.py)
# assets/ and models/ are NOT bundled; the release workflow copies assets next
# to the executables and users supply their own .gguf files in models/.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

hiddenimports = collect_submodules("dova")
for optional in ("websockets", "mcp", "sounddevice", "soundfile"):
    try:
        hiddenimports += collect_submodules(optional)
    except Exception:  # optional dependency not installed
        pass

a = Analysis(
    [str(ROOT / "dova" / "client" / "main.py"), str(ROOT / "dova" / "manager" / "main.py")],
    pathex=[str(ROOT)],
    hiddenimports=hiddenimports,
    excludes=["torch", "diffusers", "transformers"],
)
pyz = PYZ(a.pure)
client_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="keysound",
    console=False,
)
manager_exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="keysound-manager",
    console=False,
)
coll = COLLECT(client_exe, manager_exe, a.binaries, a.datas, name="keysound")

# PyInstaller spec (onedir). Build: pyinstaller keysound.spec --noconfirm
# assets/ and models/ are NOT bundled; the release workflow copies assets next
# to the executable and users supply their own .gguf files in models/.
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("source")
for optional in ("websockets", "mcp", "sounddevice", "soundfile"):
    try:
        hiddenimports += collect_submodules(optional)
    except Exception:  # optional dependency not installed
        pass

a = Analysis(
    ["main.py"],
    pathex=["."],
    hiddenimports=hiddenimports,
    excludes=["torch", "diffusers", "transformers"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="keysound",
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="keysound")

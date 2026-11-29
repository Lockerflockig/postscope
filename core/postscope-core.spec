# PyInstaller spec: builds the core (mitmproxy + API) as one executable.
# Run from the repo root via build.sh / build.ps1 (needs the UI built into ./dist first).
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], []
for pkg in ("mitmproxy", "mitmproxy_rs", "tzdata"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h
hiddenimports += collect_submodules("uvicorn")
hiddenimports += ["websockets", "httptools", "h11"]
hiddenimports += collect_submodules("websockets")  # CDP client (throttle.py)

# page script of the test recorder, read at runtime next to engine.py
datas.append((os.path.join(SPECPATH, "postscope", "automation", "recorder.js"), os.path.join("postscope", "automation")))

ui_dir = os.path.abspath(os.path.join(SPECPATH, "..", "dist"))
if os.path.isfile(os.path.join(ui_dir, "index.html")):
    datas.append((ui_dir, "ui"))

a = Analysis(
    [os.path.join(SPECPATH, "run.py")],
    pathex=[SPECPATH],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="postscope-core",
    console=True,
    upx=False,
)

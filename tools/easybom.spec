# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 多入口 onedir 规格：同一目录生成 EasyBOM.exe 与 EasyBOM-Server.exe。"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve()
for cand in [ROOT, *ROOT.parents]:
    if (cand / "easybom").is_dir() and (cand / "tools").is_dir():
        ROOT = cand
        break
HIDDEN = collect_submodules("easybom")

# 扩展包随安装目录一起分发
build_exts = sorted((ROOT / "build").glob("easybom_v*.eext"), key=lambda p: p.stat().st_mtime, reverse=True)
release_exts = sorted((ROOT / "release").glob("easybom_v*.eext"), key=lambda p: p.stat().st_mtime, reverse=True)
EXT = (build_exts or release_exts or [None])[0]
DATAS = [(str(ROOT / "README.md"), ".")]
# 包内 JSON（尤其是 eda_snapshot_basis.json）必须随冻结包复制到 _internal/easybom/；
# 漏打会导致冻结版启动 EasyBOM-Server 时在 eda_basis.py 处 FileNotFoundError。
for _json_file in sorted((ROOT / "easybom").glob("*.json")):
    DATAS.append((str(_json_file), "easybom"))
if EXT is not None:
    DATAS.append((str(EXT), "extensions"))
if (ROOT / "QUICKSTART.md").exists():
    DATAS.append((str(ROOT / "QUICKSTART.md"), "."))

a_gui = Analysis(
    [str(ROOT / "tools" / "entry_gui.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=list(DATAS),
    hiddenimports=HIDDEN,
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "_pytest", "playwright.sync_api._generated"],
    noarchive=False,
)
pyz_gui = PYZ(a_gui.pure)

a_server = Analysis(
    [str(ROOT / "tools" / "entry_server.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=[],
    hiddenimports=HIDDEN,
    hookspath=[],
    runtime_hooks=[],
    excludes=["pytest", "_pytest"],
    noarchive=False,
)
pyz_server = PYZ(a_server.pure)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name="EasyBOM",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)
exe_server = EXE(
    pyz_server,
    a_server.scripts,
    [],
    exclude_binaries=True,
    name="EasyBOM-Server",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe_gui,
    a_gui.binaries,
    a_gui.datas,
    exe_server,
    a_server.binaries,
    a_server.datas,
    strip=False,
    upx=False,
    name="EasyBOM",
)
"""构建 Windows 发布包（v0.5.4+）。

产物（release/）：
- EasyBOM-Setup-v<ver>-x64.exe    当前用户安装包（无需管理员权限）
- EasyBOM-Portable-v<ver>-x64.zip 便携版
- easybom_v<ver>.eext             嘉立创 EDA 扩展包
- SHA256SUMS.txt
- QUICKSTART.md
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
DIST = ROOT / "dist"
BUILD = ROOT / "build"
RELEASE = ROOT / "release"


def run(cmd: list[str], **kwargs) -> None:
    print("+", " ".join(str(x) for x in cmd), flush=True)
    subprocess.run(cmd, check=True, cwd=str(ROOT), **kwargs)


def version() -> str:
    sys.path.insert(0, str(ROOT))
    from easybom import __version__

    return __version__


def zip_dir(src: Path, target: Path, prefix: str = "") -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(src).as_posix()
            arc = f"{prefix}/{rel}" if prefix else rel
            zf.write(path, arc)
    print(f"已打包 {target}（{target.stat().st_size / 1024 / 1024:.1f} MB）", flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ver = version()
    print(f"构建 EasyBOM v{ver} Windows 发布包", flush=True)

    # 1) EDA 扩展
    run([PY, "tools/package_extension.py"])

    # 2) PyInstaller onedir（EasyBOM.exe + EasyBOM-Server.exe）
    run([PY, "-m", "PyInstaller", "--noconfirm", "--clean", "tools/easybom.spec"])
    app_dir = DIST / "EasyBOM"
    ext_dir = app_dir / "extensions"
    ext_dir.mkdir(parents=True, exist_ok=True)
    ext_file = BUILD / f"easybom_v{ver}.eext"
    shutil.copy2(ext_file, ext_dir / ext_file.name)
    shutil.copy2(ROOT / "QUICKSTART.md", app_dir / "QUICKSTART.md")
    shutil.copy2(ROOT / "README.md", app_dir / "README.md")
    if (ROOT / "LICENSE").exists():
        shutil.copy2(ROOT / "LICENSE", app_dir / "LICENSE")

    # 3) 卸载器（单文件窗口程序）
    run([
        PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "EasyBOM-Uninstall",
        "--distpath", str(BUILD / "uninstaller_dist"),
        "--workpath", str(BUILD / "uninstaller_work"),
        "--specpath", str(BUILD / "uninstaller_spec"),
        str(ROOT / "tools" / "uninstaller.py"),
    ])
    shutil.copy2(BUILD / "uninstaller_dist" / "EasyBOM-Uninstall.exe", app_dir / "EasyBOM-Uninstall.exe")

    # 4) 安装 payload 与便携版 zip
    payload_dir = BUILD / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    payload_zip = payload_dir / "payload.zip"
    zip_dir(app_dir, payload_zip)
    (payload_dir / "version.txt").write_text(ver, encoding="utf-8")
    portable = BUILD / f"EasyBOM-Portable-v{ver}-x64.zip"
    zip_dir(app_dir, portable, prefix=f"EasyBOM-v{ver}")

    # 5) 安装器（单文件窗口程序，内嵌 payload.zip）
    setup_name = f"EasyBOM-Setup-v{ver}-x64"
    run([
        PY, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", setup_name,
        "--add-data", f"{payload_zip};.",
        "--add-data", f"{payload_dir / 'version.txt'};.",
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "setup_work"),
        "--specpath", str(BUILD / "setup_spec"),
        str(ROOT / "tools" / "installer.py"),
    ])
    setup_exe = DIST / f"{setup_name}.exe"

    # 6) 汇总到 release/
    RELEASE.mkdir(parents=True, exist_ok=True)
    artifacts = [
        setup_exe,
        portable,
        ext_file,
    ]
    for item in artifacts:
        shutil.copy2(item, RELEASE / item.name)
    shutil.copy2(ROOT / "QUICKSTART.md", RELEASE / "QUICKSTART.md")
    lines = []
    for name in (f"{setup_name}.exe", portable.name, ext_file.name, "QUICKSTART.md"):
        path = RELEASE / name
        lines.append(f"{sha256(path)}  {name}")
    (RELEASE / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n发布产物：", flush=True)
    for item in sorted(RELEASE.iterdir()):
        if item.is_file():
            print(f"  {item.name}  {item.stat().st_size / 1024 / 1024:.2f} MB", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
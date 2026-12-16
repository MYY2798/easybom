"""EasyBOM Windows 安装器（v0.5.4）。

无管理员权限的当前用户安装：默认装到 %LOCALAPPDATA%\\Programs\\EasyBOM，
创建开始菜单/桌面快捷方式，写入 HKCU 卸载登记项；支持静默安装：
``EasyBOM-Setup-v0.5.4-x64.exe --silent --install-dir "D:\\Tools\\EasyBOM" --no-launch``。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

APP_NAME = "EasyBOM"


def _resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def payload_path() -> Path:
    return _resource_dir() / "payload.zip"


def version() -> str:
    for cand in (_resource_dir() / "version.txt",):
        try:
            return cand.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    return "0.0.0"


def default_install_dir() -> Path:
    base = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Programs" / APP_NAME


def _start_menu_dir() -> Path:
    appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME


def _desktop_link() -> Path:
    # 兼容 OneDrive 桌面重定向：优先读 Windows 注册表里的 Desktop 路径
    desktop = Path.home() / "Desktop"
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
                raw, _ = winreg.QueryValueEx(key, "Desktop")
            desktop = Path(os.path.expandvars(str(raw)))
        except Exception:
            pass
    return desktop / "EasyBOM.lnk"


def create_shortcut(link_path: Path, target: Path, args: str = "", working_dir: Path | None = None) -> None:
    """用系统自带 WScript.Shell 创建 .lnk，不依赖 pywin32。"""
    link_path.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{str(link_path).replace(chr(39), chr(39) * 2)}'); "
        f"$s.TargetPath = '{str(target).replace(chr(39), chr(39) * 2)}'; "
        f"$s.Arguments = '{args.replace(chr(39), chr(39) * 2)}'; "
        f"$s.WorkingDirectory = '{str(working_dir or target.parent).replace(chr(39), chr(39) * 2)}'; "
        f"$s.IconLocation = '{str(target).replace(chr(39), chr(39) * 2)},0'; "
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                   capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _write_uninstall_registry(install_dir: Path, ver: str) -> None:
    if os.name != "nt":
        return
    import winreg

    exe = install_dir / "EasyBOM.exe"
    uninstaller = install_dir / "EasyBOM-Uninstall.exe"
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyBOM"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        values = {
            "DisplayName": "EasyBOM",
            "DisplayVersion": ver,
            "Publisher": "EasyBOM",
            "DisplayIcon": str(exe),
            "InstallLocation": str(install_dir),
            "UninstallString": f'"{uninstaller}"',
            "QuietUninstallString": f'"{uninstaller}" --silent --keep-data',
            "Comments": "硬件工程物料与改版审计助手",
        }
        for name, value in values.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(key, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(key, "NoRepair", 0, winreg.REG_DWORD, 1)


def install(install_dir: Path, *, desktop_shortcut: bool = True, launch: bool = True,
            progress=None) -> dict:
    """解压 payload、建快捷方式、登记卸载；返回安装摘要。"""
    install_dir = Path(install_dir).expanduser()
    if len(str(install_dir.resolve())) < 6:
        raise ValueError("安装目录不能是磁盘根目录")
    payload = payload_path()
    if not payload.is_file():
        raise FileNotFoundError(f"安装包缺少 payload.zip：{payload}")

    def step(text: str) -> None:
        if progress:
            progress(text)

    step("正在准备安装目录…")
    install_dir.mkdir(parents=True, exist_ok=True)
    step("正在解压程序文件…")
    with zipfile.ZipFile(payload) as zf:
        for info in zf.infolist():
            # zip 由构建脚本生成，这里仍做一次路径穿越防护
            dest = (install_dir / info.filename).resolve()
            if not str(dest).startswith(str(install_dir.resolve())):
                raise ValueError("安装包包含非法路径")
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    # 确保卸载器存在（新版本安装包可能升级了旧目录）
    exe = install_dir / "EasyBOM.exe"
    if not exe.exists():
        raise RuntimeError("安装包内容不完整：缺少 EasyBOM.exe")

    step("正在创建快捷方式…")
    start_dir = _start_menu_dir()
    start_dir.mkdir(parents=True, exist_ok=True)
    create_shortcut(start_dir / "EasyBOM.lnk", exe, working_dir=install_dir)
    uninstaller = install_dir / "EasyBOM-Uninstall.exe"
    if uninstaller.exists():
        create_shortcut(start_dir / "卸载 EasyBOM.lnk", uninstaller, working_dir=install_dir)
    if desktop_shortcut:
        create_shortcut(_desktop_link(), exe, working_dir=install_dir)

    step("正在登记卸载信息…")
    _write_uninstall_registry(install_dir, version())
    step("安装完成")

    if launch and exe.exists():
        subprocess.Popen([str(exe)], cwd=str(install_dir), close_fds=True)
    return {
        "ok": True,
        "version": version(),
        "installDir": str(install_dir),
        "desktopShortcut": desktop_shortcut,
        "launched": bool(launch),
    }


def _run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title(f"EasyBOM v{version()} 安装")
    root.geometry("620x430")
    root.configure(bg="#f4f6f8")
    try:
        root.iconbitmap(default="")
    except Exception:
        pass

    title = ttk.Label(root, text=f"EasyBOM v{version()} · 硬件 BOM 质量助手",
                      font=("Microsoft YaHei UI", 16, "bold"), foreground="#16324f")
    title.pack(anchor="w", padx=24, pady=(20, 6))
    sub = ttk.Label(root, text="安装到当前用户目录，无需管理员权限、无需安装 Python。",
                    foreground="#52606d")
    sub.pack(anchor="w", padx=24)

    box = ttk.Frame(root, padding=14)
    box.pack(fill="x", padx=24, pady=14)
    ttk.Label(box, text="安装目录", width=10).grid(row=0, column=0, sticky="w", pady=6)
    dir_var = tk.StringVar(value=str(default_install_dir()))
    entry = ttk.Entry(box, textvariable=dir_var, width=54)
    entry.grid(row=0, column=1, sticky="ew", pady=6)

    def browse() -> None:
        picked = filedialog.askdirectory(initialdir=dir_var.get() or str(default_install_dir()))
        if picked:
            dir_var.set(str(Path(picked) / APP_NAME) if Path(picked).name.lower() != APP_NAME.lower() else picked)

    ttk.Button(box, text="浏览…", command=browse).grid(row=0, column=2, padx=(8, 0), pady=6)
    desktop_var = tk.BooleanVar(value=True)
    launch_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(box, text="创建桌面快捷方式", variable=desktop_var).grid(row=1, column=1, sticky="w", pady=4)
    ttk.Checkbutton(box, text="安装完成后启动 EasyBOM", variable=launch_var).grid(row=2, column=1, sticky="w", pady=4)
    box.columnconfigure(1, weight=1)

    status = tk.StringVar(value="点击「立即安装」开始")
    ttk.Label(root, textvariable=status, foreground="#334e68").pack(anchor="w", padx=24, pady=(4, 10))

    buttons = ttk.Frame(root)
    buttons.pack(fill="x", padx=24, pady=(0, 18))
    install_btn = ttk.Button(buttons, text="立即安装")
    install_btn.pack(side="right")

    def do_install() -> None:
        install_btn.configure(state="disabled")
        status.set("正在安装…")
        root.update_idletasks()
        try:
            result = install(Path(dir_var.get().strip()), desktop_shortcut=desktop_var.get(),
                             launch=launch_var.get(), progress=status.set)
        except Exception as exc:
            status.set("安装失败")
            messagebox.showerror("EasyBOM 安装失败", str(exc))
            install_btn.configure(state="normal")
            return
        messagebox.showinfo(
            "EasyBOM 安装完成",
            f"EasyBOM v{result['version']} 已安装到：\n{result['installDir']}\n\n"
            "启动器打开后可点击「打开审计工作台」或「安装 EDA 扩展」。",
        )
        root.destroy()

    install_btn.configure(command=do_install)
    ttk.Button(buttons, text="取消", command=root.destroy).pack(side="right", padx=(0, 8))
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # argparse 不支持 "/S" 形式的 Windows 风格开关，先统一转换成 --silent
    raw_argv = ["--silent" if a.upper() in {"/S", "/SILENT", "/VERYSILENT"} else a for a in raw_argv]
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--silent", dest="silent", action="store_true")
    parser.add_argument("--install-dir", default="")
    parser.add_argument("--no-desktop", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(raw_argv)
    if args.silent:
        import json

        target = Path(args.install_dir) if args.install_dir else default_install_dir()
        result = install(target, desktop_shortcut=not args.no_desktop, launch=not args.no_launch)
        if args.json and sys.stdout:
            print(json.dumps(result, ensure_ascii=False))
        return 0
    return _run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
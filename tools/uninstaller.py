"""EasyBOM 卸载器（随安装目录分发）。

支持图形界面询问是否保留用户数据；静默卸载：``EasyBOM-Uninstall.exe --silent --keep-data``。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

APP_NAME = "EasyBOM"


def _install_dir() -> Path:
    return Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent


def _data_dirs() -> list[Path]:
    dirs: list[Path] = []
    appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    local = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    dirs.append(Path(appdata) / "easybom")
    dirs.append(Path(local) / "EasyBOM")
    return dirs


def _remove_shortcuts() -> None:
    if os.name != "nt":
        return
    appdata = os.getenv("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    start_dir = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME
    if start_dir.exists():
        shutil.rmtree(start_dir, ignore_errors=True)
    desktop = Path.home() / "Desktop"
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            raw, _ = winreg.QueryValueEx(key, "Desktop")
        desktop = Path(os.path.expandvars(str(raw)))
    except Exception:
        pass
    try:
        (desktop / "EasyBOM.lnk").unlink(missing_ok=True)
    except OSError:
        pass


def _remove_registry() -> None:
    if os.name != "nt":
        return
    import winreg

    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER,
                         r"Software\Microsoft\Windows\CurrentVersion\Uninstall\EasyBOM")
    except FileNotFoundError:
        pass


def _remove_autostart_value() -> None:
    if os.name != "nt":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, "EasyBOM")
    except FileNotFoundError:
        pass
    except Exception:
        pass


def uninstall(*, keep_data: bool = True, progress=None) -> dict:
    install_dir = _install_dir()
    current_exe = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()

    def step(text: str) -> None:
        if progress:
            progress(text)

    step("正在移除快捷方式与卸载登记…")
    _remove_shortcuts()
    _remove_registry()
    _remove_autostart_value()

    step("正在删除程序文件…")
    for child in list(install_dir.iterdir()):
        try:
            if child.resolve() == current_exe:
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        except OSError:
            pass

    removed_data = []
    if not keep_data:
        step("正在删除用户配置与日志…")
        for d in _data_dirs():
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
                removed_data.append(str(d))

    # 运行中的卸载器无法删除自身所在目录：交给 cmd 在进程退出后清理
    if os.name == "nt":
        try:
            # 用 ping 延迟 2 秒替代 timeout；传给 cmd 的整条命令行用字符串形式保留路径引号
            cmd = f'cmd.exe /c ping -n 3 127.0.0.1 >nul & rmdir /s /q "{install_dir}"'
            subprocess.Popen(cmd, cwd=str(install_dir.parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass
    else:
        shutil.rmtree(install_dir, ignore_errors=True)

    return {"ok": True, "installDir": str(install_dir), "keptData": keep_data, "removedData": removed_data}


def _run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox, ttk

    root = tk.Tk()
    root.title("卸载 EasyBOM")
    root.geometry("480x260")
    root.configure(bg="#f4f6f8")
    ttk.Label(root, text="卸载 EasyBOM", font=("Microsoft YaHei UI", 16, "bold"),
              foreground="#16324f").pack(anchor="w", padx=22, pady=(20, 8))
    ttk.Label(root, text=f"将删除程序目录：\n{_install_dir()}", foreground="#52606d").pack(anchor="w", padx=22)
    keep_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(root, text="保留用户配置、规则与日志（推荐）", variable=keep_var).pack(anchor="w", padx=22, pady=16)

    def do_uninstall() -> None:
        if not messagebox.askyesno("确认卸载", "确定要卸载 EasyBOM 吗？"):
            return
        try:
            uninstall(keep_data=bool(keep_var.get()))
        except Exception as exc:
            messagebox.showerror("卸载失败", str(exc))
            return
        messagebox.showinfo("EasyBOM", "已卸载 EasyBOM。感谢使用！")
        root.destroy()

    bar = ttk.Frame(root)
    bar.pack(fill="x", padx=22, pady=(8, 0))
    ttk.Button(bar, text="取消", command=root.destroy).pack(side="right", padx=(8, 0))
    ttk.Button(bar, text="卸载", command=do_uninstall).pack(side="right")
    root.mainloop()
    return 0


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    raw_argv = ["--silent" if a.upper() in {"/S", "/SILENT", "/VERYSILENT"} else a for a in raw_argv]
    parser = argparse.ArgumentParser()
    parser.add_argument("--silent", dest="silent", action="store_true")
    parser.add_argument("--keep-data", action="store_true")
    parser.add_argument("--remove-data", action="store_true")
    args = parser.parse_args(raw_argv)
    if args.silent:
        keep = not args.remove_data
        result = uninstall(keep_data=keep)
        import json

        if sys.stdout:
            print(json.dumps(result, ensure_ascii=False))
        return 0
    return _run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
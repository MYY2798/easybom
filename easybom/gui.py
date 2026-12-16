"""Windows 桌面启动器（v0.5.4）。

设计目标：普通用户安装后双击 EasyBOM.exe 即可使用，不需要命令行、Python 或
手动执行 ``easybom serve``。启动器负责：
1. 探测是否已有 EasyBOM 服务在运行（重复启动直接复用，不起第二个冲突服务）；
2. 没有则挑选空闲端口启动本地服务（默认 8787 起，被其他程序占用时自动往后找）；
3. 显示服务/EDA 扩展/AI 配置状态；
4. 提供打开审计台、安装 EDA 扩展、运行诊断、检查更新与登录自启动。

模块顶层不导入 tkinter/winreg，保证 Linux CI 上也能安全 import 并测试纯逻辑函数。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import __version__

DEFAULT_PORT = 8787
PORT_TRIES = 20


def _local_opener():
    """访问 127.0.0.1 时绕过系统代理，避免公司代理把本机请求转走。"""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def probe_health(base_url: str, timeout: float = 0.6) -> Optional[Dict[str, Any]]:
    """探测一个地址是否是 EasyBOM 服务；是则返回 health JSON，否则 None。"""
    url = base_url.rstrip("/") + "/api/health"
    try:
        with _local_opener().open(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    # 兼容 v0.5.3 及更早版本（health 无 application 字段，但有 ok/version）
    app = data.get("application")
    if app not in (None, "", "EasyBOM"):
        return None
    if not (data.get("ok") or data.get("status") == "ok"):
        return None
    return data


def find_existing_server(host: str = "127.0.0.1", start: int = DEFAULT_PORT,
                         tries: int = PORT_TRIES) -> Optional[str]:
    """按端口顺序找已在运行的 EasyBOM 服务，返回 base_url 或 None。"""
    for port in range(start, start + tries):
        base = f"http://{host}:{port}"
        if probe_health(base, timeout=0.25):
            return base
    return None


def _port_available(host: str, port: int) -> bool:
    """端口空闲判断：先确认真连不上（Windows 上已有监听），再试 bind。"""
    try:
        with socket.create_connection((host, port), timeout=0.15):
            return False
    except OSError:
        pass
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def pick_free_port(host: str = "127.0.0.1", start: int = DEFAULT_PORT,
                   tries: int = PORT_TRIES) -> int:
    """从 start 起找一个能绑定的端口；全被占用抛 RuntimeError。"""
    for port in range(start, start + tries):
        if _port_available(host, port):
            return port
    raise RuntimeError(f"{start}-{start + tries - 1} 端口都被占用，无法启动本地服务")


def server_command(port: int) -> List[str]:
    """返回启动本地服务的命令：打包后调用同目录 EasyBOM-Server.exe，开发环境用当前 Python。"""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).with_name("EasyBOM-Server.exe")
        if exe.exists():
            return [str(exe), "serve", "--no-open", "--port", str(port)]
    return [sys.executable, "-m", "easybom", "serve", "--no-open", "--port", str(port)]


def log_dir() -> Path:
    base = os.getenv("LOCALAPPDATA") or temp_dir()
    path = Path(base) / "EasyBOM" / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def temp_dir() -> str:
    import tempfile

    return tempfile.gettempdir()


def extension_candidates() -> List[Path]:
    """扩展包查找顺序：安装目录 extensions/ → 源码 release/ → build/。"""
    roots: List[Path] = []
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        roots.append(base / "extensions")
        roots.append(base / "_internal" / "extensions")
    repo = Path(__file__).resolve().parents[1]
    roots.extend([repo / "release", repo / "build", repo / "extension"])
    out: List[Path] = []
    seen = set()
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.eext"), key=lambda p: p.stat().st_mtime, reverse=True):
            key = str(path.resolve())
            if key not in seen:
                seen.add(key)
                out.append(path)
    return out


def extension_path() -> Optional[Path]:
    items = extension_candidates()
    return items[0] if items else None


def start_server_process(port: int) -> subprocess.Popen:
    """后台启动服务并把日志写到 LOCALAPPDATA/EasyBOM/logs/server.log。"""
    cmd = server_command(port)
    log_path = log_dir() / "server.log"
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    logf = open(log_path, "a", encoding="utf-8")
    try:
        logf.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} start {' '.join(cmd)} ---\n")
        logf.flush()
        return subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT,
                                creationflags=flags, close_fds=(os.name != "nt"))
    finally:
        logf.close()


def wait_for_health(port: int, timeout: float = 12.0) -> Optional[str]:
    """等服务就绪；同时覆盖 bind_server 自动换下几个端口的情况。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        for candidate in range(port, port + 5):
            base = f"http://127.0.0.1:{candidate}"
            if probe_health(base, timeout=0.3):
                return base
        time.sleep(0.15)
    return None


def _autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" -m easybom.gui'


def is_autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            value, _ = winreg.QueryValueEx(key, "EasyBOM")
        return bool(str(value).strip())
    except Exception:
        return False


def set_autostart(enabled: bool) -> None:
    """写入/删除当前用户的 Windows 登录自启动项（无需管理员权限）。"""
    if os.name != "nt":
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion\Run",
                        0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "EasyBOM", 0, winreg.REG_SZ, _autostart_command())
        else:
            try:
                winreg.DeleteValue(key, "EasyBOM")
            except FileNotFoundError:
                pass


def ai_configured() -> bool:
    try:
        from . import ai as ai_adapter

        return bool(ai_adapter._providers())
    except Exception:
        return False


def _run_gui() -> int:
    import tkinter as tk
    from tkinter import messagebox, scrolledtext, ttk

    class Launcher(tk.Tk):
        def __init__(self) -> None:
            super().__init__()
            self.title(f"EasyBOM v{__version__} · 硬件 BOM 质量助手")
            self.geometry("640x520")
            self.minsize(600, 480)
            self.configure(bg="#f4f6f8")
            self.base_url = ""
            self.server_proc: Optional[subprocess.Popen] = None
            self.server_reused = False
            self._build_ui()
            self.protocol("WM_DELETE_WINDOW", self.on_close)
            self.after(120, self.ensure_service)

        def _build_ui(self) -> None:
            style = ttk.Style(self)
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure("Title.TLabel", font=("Microsoft YaHei UI", 18, "bold"), background="#f4f6f8", foreground="#16324f")
            style.configure("Sub.TLabel", font=("Microsoft YaHei UI", 10), background="#f4f6f8", foreground="#52606d")
            style.configure("Card.TFrame", background="#ffffff")
            style.configure("Card.TLabel", background="#ffffff", font=("Microsoft YaHei UI", 10))
            style.configure("Value.TLabel", background="#ffffff", font=("Microsoft YaHei UI", 10, "bold"), foreground="#16324f")
            style.configure("Action.TButton", font=("Microsoft YaHei UI", 10))

            outer = tk.Frame(self, bg="#f4f6f8")
            outer.pack(fill="both", expand=True, padx=22, pady=18)
            ttk.Label(outer, text="EasyBOM", style="Title.TLabel").pack(anchor="w")
            ttk.Label(outer, text="硬件 BOM 质量助手 · 本地离线审计 / AI 复核 / 采购参数核对", style="Sub.TLabel").pack(anchor="w", pady=(2, 12))

            card = ttk.Frame(outer, style="Card.TFrame", padding=14)
            card.pack(fill="x")
            self.var_service = tk.StringVar(value="正在检查本地服务…")
            self.var_eda = tk.StringVar(value="检查扩展包…")
            self.var_ai = tk.StringVar(value="检查 AI 配置…")
            self.var_url = tk.StringVar(value="—")
            self.var_ver = tk.StringVar(value=f"v{__version__}")

            def row(r: int, label: str, var: tk.StringVar) -> None:
                ttk.Label(card, text=label, style="Card.TLabel", width=15).grid(row=r, column=0, sticky="w", pady=4)
                ttk.Label(card, textvariable=var, style="Value.TLabel").grid(row=r, column=1, sticky="w", pady=4)

            row(0, "本地审计服务", self.var_service)
            row(1, "本地服务地址", self.var_url)
            row(2, "EDA 扩展包", self.var_eda)
            row(3, "AI 服务", self.var_ai)
            row(4, "当前版本", self.var_ver)

            actions = ttk.Frame(outer)
            actions.pack(fill="x", pady=(14, 6))
            self.btn_open = ttk.Button(actions, text="打开审计工作台", style="Action.TButton", command=self.open_workbench)
            self.btn_open.grid(row=0, column=0, padx=(0, 8), pady=5, sticky="ew")
            self.btn_ext = ttk.Button(actions, text="安装 EDA 扩展", command=self.install_extension)
            self.btn_ext.grid(row=0, column=1, padx=4, pady=5, sticky="ew")
            self.btn_diag = ttk.Button(actions, text="运行诊断", command=self.run_diag)
            self.btn_diag.grid(row=1, column=0, padx=(0, 8), pady=5, sticky="ew")
            self.btn_update = ttk.Button(actions, text="检查更新", command=self.check_update)
            self.btn_update.grid(row=1, column=1, padx=4, pady=5, sticky="ew")
            actions.columnconfigure(0, weight=1)
            actions.columnconfigure(1, weight=1)

            self.var_auto = tk.BooleanVar(value=is_autostart_enabled())
            self.chk_auto = ttk.Checkbutton(outer, text="登录 Windows 后自动启动 EasyBOM", variable=self.var_auto, command=self.toggle_autostart)
            self.chk_auto.pack(anchor="w", pady=(8, 2))
            ttk.Label(outer, text="关闭启动器会停止本次由它启动的本地服务；重复打开会复用已运行的服务。",
                      style="Sub.TLabel").pack(anchor="w")

            bottom = ttk.Frame(outer)
            bottom.pack(fill="x", pady=(12, 0))
            ttk.Button(bottom, text="退出", command=self.on_close).pack(side="right")
            ttk.Label(bottom, text="数据只在本机处理 · 扩展包可随安装目录一起分发", style="Sub.TLabel").pack(side="left")

        def ensure_service(self) -> None:
            existing = find_existing_server()
            if existing:
                self.base_url = existing
                self.server_reused = True
                self.var_service.set("● 正常运行（复用已有服务）")
                self.var_url.set(existing)
            else:
                try:
                    port = pick_free_port()
                    self.var_service.set(f"正在启动本地服务（端口 {port}）…")
                    self.var_url.set(f"http://127.0.0.1:{port}")
                    self.update_idletasks()
                    self.server_proc = start_server_process(port)
                    base = wait_for_health(port)
                    if not base:
                        raise RuntimeError("本地服务启动超时，请点击「运行诊断」查看日志")
                    self.base_url = base
                    self.var_service.set("● 正常运行")
                    self.var_url.set(base)
                except Exception as exc:
                    self.var_service.set("✕ 启动失败")
                    messagebox.showerror("EasyBOM 启动失败", f"{exc}\n\n日志目录：{log_dir()}")
            ext = extension_path()
            if ext:
                self.var_eda.set(f"已随安装包提供（{ext.name}）")
            else:
                self.var_eda.set("未找到 .eext，可到 GitHub Release 下载")
            self.var_ai.set("已配置" if ai_configured() else "未配置（离线功能正常）")

        def open_workbench(self) -> None:
            if not self.base_url:
                messagebox.showwarning("EasyBOM", "本地服务还没有就绪，请稍后再试或运行诊断。")
                return
            webbrowser.open(self.base_url + "/")

        def install_extension(self) -> None:
            ext = extension_path()
            if not ext:
                messagebox.showwarning("安装 EDA 扩展", "未找到 .eext 扩展包，请重新下载完整安装包。")
                return
            try:
                self.clipboard_clear()
                self.clipboard_append(str(ext))
            except Exception:
                pass
            try:
                if os.name == "nt":
                    os.startfile(str(ext.parent))  # type: ignore[attr-defined]
                else:
                    webbrowser.open(ext.parent.as_uri())
            except Exception:
                pass
            messagebox.showinfo(
                "安装 EDA 扩展",
                f"扩展包位置：\n{ext}\n\n路径已复制到剪贴板。\n\n"
                "请在嘉立创 EDA 专业版中：\n"
                "设置 / 高级 → 扩展管理 → 导入扩展，选择该 .eext 文件；\n"
                "安装后打开工程的「高级 → EasyBOM → BOM 审计…」即可使用。",
            )

        def run_diag(self) -> None:
            from .doctor import doctor_markdown, run_doctor

            report = run_doctor(self.base_url or "")
            text = doctor_markdown(report)
            if not self.base_url:
                text += f"\n\n最近的服务日志：\n{log_dir() / 'server.log'}"
            win = tk.Toplevel(self)
            win.title(f"EasyBOM 环境诊断 · v{__version__}")
            win.geometry("720x480")
            box = scrolledtext.ScrolledText(win, wrap="word", font=("Consolas", 10))
            box.pack(fill="both", expand=True, padx=12, pady=12)
            box.insert("1.0", text)
            box.configure(state="disabled")
            ttk.Button(win, text="关闭", command=win.destroy).pack(pady=(0, 10))

        def check_update(self) -> None:
            webbrowser.open("https://github.com/MYY2798/easybom/releases")

        def toggle_autostart(self) -> None:
            try:
                set_autostart(bool(self.var_auto.get()))
            except Exception as exc:
                self.var_auto.set(not bool(self.var_auto.get()))
                messagebox.showwarning("登录自启动", f"写入自启动设置失败：{exc}")

        def on_close(self) -> None:
            if self.server_proc is not None and self.server_proc.poll() is None and not self.server_reused:
                try:
                    self.server_proc.terminate()
                    self.server_proc.wait(timeout=3)
                except Exception:
                    try:
                        self.server_proc.kill()
                    except Exception:
                        pass
            self.destroy()

    app = Launcher()
    app.mainloop()
    return 0


def main() -> int:
    return _run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
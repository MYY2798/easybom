"""PyInstaller 入口：本地服务（命令行参数与 easybom 一致）。"""
import sys

# Windows 控制台默认代码页可能不是 UTF-8；PyInstaller 打包后统一用 UTF-8 输出，
# 避免 doctor/审计报告里的中文在 PowerShell/管道中变乱码。
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

from easybom.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
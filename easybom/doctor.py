"""EasyBOM 环境自诊断（v0.5.4）。

给安装包用户一个不依赖命令行知识的排障入口：检查运行环境、规则资源、页面
资源、配置目录写入、BOM/CPL 解析、本地服务与 AI 配置状态。输出不含 API Key、
Cookie、完整 BOM 或用户隐私路径以外的敏感内容。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__


def _check(name: str, status: str, message: str) -> Dict[str, str]:
    return {"name": name, "status": status, "message": message}


def _probe_service(url: str, timeout: float = 1.2) -> Optional[Dict[str, Any]]:
    """探测 /api/health；只认 application=EasyBOM（兼容旧版没有该字段的响应）。"""
    base = (url or "http://127.0.0.1:8787").rstrip("/")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(base + "/api/health", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    app = str(data.get("application") or "EasyBOM")
    if app != "EasyBOM" or not data.get("ok", False):
        return None
    return data


def _service_url(override: str = "") -> str:
    raw = (override or os.getenv("EASYBOM_SERVICE_URL", "") or "http://127.0.0.1:8787").strip()
    return raw.rstrip("/")


def run_doctor(service_url: str = "") -> Dict[str, Any]:
    """执行所有诊断项，返回 ``{"ok": bool, "version": ..., "checks": [...]}``。"""
    checks: List[Dict[str, str]] = []

    py = sys.version_info
    runtime = "安装包内置运行时" if getattr(sys, "frozen", False) else f"Python {py.major}.{py.minor}.{py.micro}"
    if py >= (3, 10):
        checks.append(_check("运行环境", "PASS", runtime))
    else:
        checks.append(_check("运行环境", "FAIL", f"{runtime} 过低，需要 Python 3.10+"))

    try:
        from .rules import RULESET_LEVELS, SUPPLY_RULE_LEVEL, ruleset_info

        total_rules = len(RULESET_LEVELS) + len(SUPPLY_RULE_LEVEL)
        checks.append(_check("本地规则资源", "PASS", f"规则 {total_rules} 条（{ruleset_info()}）"))
    except Exception as exc:  # pragma: no cover - 缺模块时诊断自身要能报出来
        checks.append(_check("本地规则资源", "FAIL", f"规则模块加载失败：{exc}"))

    try:
        from .server_page import PAGE_HTML

        if len(PAGE_HTML) > 1000 and "EasyBOM" in PAGE_HTML:
            checks.append(_check("Web 审计台资源", "PASS", f"页面内联完整（{len(PAGE_HTML):,} 字符）"))
        else:
            checks.append(_check("Web 审计台资源", "FAIL", "页面资源异常或过短"))
    except Exception as exc:
        checks.append(_check("Web 审计台资源", "FAIL", f"页面模块加载失败：{exc}"))

    try:
        from . import userconfig

        cdir = userconfig.config_dir()
        cdir.mkdir(parents=True, exist_ok=True)
        probe = cdir / ".doctor_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        checks.append(_check("配置目录可写", "PASS", str(cdir)))
    except Exception as exc:
        checks.append(_check("配置目录可写", "FAIL", f"配置目录不可写：{exc}"))

    try:
        from .io import load_csv

        with tempfile.TemporaryDirectory(prefix="easybom-doctor-") as tmp:
            bom = Path(tmp) / "bom.csv"
            bom.write_text(
                "位号,参数值,封装,数量,制造商料号,供应商料号,分类\n"
                "R1,10k,0603,1,RC0603FR-0710KL,C25804,电阻\n",
                encoding="utf-8",
            )
            items = load_csv(bom)
        if len(items) == 1 and items[0].designators == ["R1"] and items[0].quantity == 1:
            checks.append(_check("BOM 文件解析", "PASS", "样例 CSV 解析正常"))
        else:
            checks.append(_check("BOM 文件解析", "FAIL", "样例 BOM 解析结果不符合预期"))
    except Exception as exc:
        checks.append(_check("BOM 文件解析", "FAIL", f"BOM 解析失败：{exc}"))

    try:
        from .cpl import parse_cpl

        with tempfile.TemporaryDirectory(prefix="easybom-doctor-") as tmp:
            cpl = Path(tmp) / "cpl.csv"
            cpl.write_text(
                "Designator,Val,Package,Mid X,Mid Y,Rotation,Layer\n"
                "R1,10k,0603,1.0,2.0,0,Top\n",
                encoding="utf-8",
            )
            parsed = parse_cpl(cpl)
        if len(parsed.rows) == 1 and parsed.rows[0].designator == "R1":
            checks.append(_check("CPL 文件解析", "PASS", "样例坐标文件解析正常"))
        else:
            checks.append(_check("CPL 文件解析", "FAIL", "样例 CPL 解析结果不符合预期"))
    except Exception as exc:
        checks.append(_check("CPL 文件解析", "FAIL", f"CPL 解析失败：{exc}"))

    url = _service_url(service_url)
    health = _probe_service(url)
    if health:
        checks.append(_check(
            "本地服务",
            "PASS",
            f"{url} 正常运行（EasyBOM v{health.get('version', '?')}）",
        ))
    else:
        checks.append(_check("本地服务", "INFO", f"{url} 暂未启动；打开启动器会自动启动服务"))

    try:
        from . import ai as ai_adapter

        providers = ai_adapter._providers()
        if providers:
            names = "、".join(str(p[0]) for p in providers) if isinstance(providers[0], (list, tuple)) else ""
            checks.append(_check("AI 服务", "INFO", f"已配置模型服务{('（' + names + '）') if names else ''}"))
        else:
            checks.append(_check("AI 服务", "INFO", "未配置 AI 服务，离线规则功能正常"))
    except Exception as exc:
        checks.append(_check("AI 服务", "INFO", f"AI 配置状态未读取：{exc}"))

    checks.append(_check("EDA 扩展连接", "INFO", "从嘉立创 EDA 打开审计台后才会建立扩展连接"))

    ok = all(c["status"] != "FAIL" for c in checks)
    return {"ok": ok, "version": __version__, "checks": checks}


def doctor_markdown(report: Dict[str, Any]) -> str:
    """把诊断结果排成终端/启动器可读的文本。"""
    lines = [f"EasyBOM 环境诊断（v{report.get('version', __version__)}）"]
    for item in report.get("checks") or []:
        lines.append(f"[{item['status']}] {item['name']}：{item['message']}")
    lines.append("诊断完成" if report.get("ok") else "诊断发现问题，请查看 FAIL 项")
    return "\n".join(lines)
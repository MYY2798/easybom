"""嘉立创 EDA CLI / .eprj3 工程接入层。

本模块只负责通过本机已安装的 lceda-pro CLI 打开工程、读取图页信息并导出 BOM，
不绕过 EDA 工程数据，也不把预设样例结果当作真实工程输出。
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .io import load_bom

# 默认使用本机安装路径；允许通过环境变量覆盖，便于更换 EDA 安装目录。
DEFAULT_EDA_EXE = r"C:\Program Files\lceda-pro\lceda-pro.exe"
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


def _eda_exe() -> str:
    return os.environ.get("EASYBOM_EDA_EXE", DEFAULT_EDA_EXE)


def _run_cli(args: List[str], timeout: int = 120) -> Dict[str, Any]:
    """执行 lceda-pro CLI，并从最后一行 JSON 读取返回值。"""
    completed = subprocess.run(
        [_eda_exe(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    output = completed.stdout or ""
    for line in reversed(output.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            data = json.loads(line)
            if not data.get("ok", False):
                raise RuntimeError(f"EDA CLI 返回错误：{data.get('error')}")
            return data.get("value", {})

    raise RuntimeError(f"无法解析 EDA CLI 返回：{output}\n{completed.stderr}")


def open_project(project_path: str | Path, headless: bool = False) -> Dict[str, Any]:
    """打开 .eprj3 工程并返回会话信息。"""
    project = Path(project_path)
    return _run_cli([
        "open",
        "--path",
        str(project),
        "--headless",
        str(headless).lower(),
    ])


def invoke_script(session_id: str, script_name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """在指定 EDA 会话命令空间内执行 JS 探活/导出脚本。"""
    script_path = TOOLS_DIR / script_name
    cli_args = ["invoke", "--session", session_id, "--code-file", str(script_path)]
    if args:
        cli_args.extend(["--args", json.dumps(args, ensure_ascii=False)])
    return _run_cli(cli_args, timeout=120)


def wait_ready(session_id: str, project_path: str | Path) -> Dict[str, Any]:
    """等待工程树和工程数据完成加载。"""
    return invoke_script(session_id, "wait_ready.js", {"path": str(project_path)})


def list_pages(session_id: str) -> List[Dict[str, Any]]:
    """读取工程内原理图图页、器件数量和 BOM 导出名；工程树异步加载时短暂重试。"""
    last_error: Optional[RuntimeError] = None
    for _ in range(3):
        try:
            value = invoke_script(session_id, "probe_eda_pages.js")
            return value.get("pages", [])
        except RuntimeError as error:
            last_error = error
            time.sleep(2)
    raise last_error or RuntimeError("读取工程图页失败")


def export_page_bom(session_id: str, page_uuid: str, output_csv: str | Path) -> Dict[str, Any]:
    """把指定图页的 BOM 导出为 CSV 文件。"""
    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    return invoke_script(session_id, "export_bom.js", {
        "pageUuid": page_uuid,
        "path": str(output),
    })


def choose_main_page(pages: List[Dict[str, Any]]) -> Dict[str, Any]:
    """选择器件数最多的图页；普通单页工程通常就是主原理图。"""
    if not pages:
        raise RuntimeError("工程内没有可读的原理图图页")
    return max(pages, key=lambda page: page.get("componentCount") or 0)


def load_project_bom(
    project_path: str | Path,
    output_csv: str | Path,
    headless: bool = False,
) -> tuple[List, Dict[str, Any]]:
    """从 .eprj3 工程导出 BOM，并交给 EasyBOM 现有解析流程。"""
    session = open_project(project_path, headless=headless)
    session_id = session["sessionId"]
    wait_ready(session_id, project_path)
    pages = list_pages(session_id)
    main_page = choose_main_page(pages)
    export_result = export_page_bom(session_id, main_page["uuid"], output_csv)
    items = load_bom(output_csv)
    evidence = {
        "sessionId": session_id,
        "projectPath": str(project_path),
        "page": main_page,
        "export": export_result,
        "itemCount": len(items),
    }
    return items, evidence

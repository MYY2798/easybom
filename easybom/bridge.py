"""嘉立创 EDA CLI / .eprj3 工程接入层。

本模块只负责通过本机已安装的 lceda-pro CLI 打开工程、读取图页信息并导出 BOM，
不绕过 EDA 工程数据，也不把预设样例结果当作真实工程输出。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .io import load_bom

# 默认使用本机安装路径；允许通过环境变量覆盖，便于更换 EDA 安装目录。
DEFAULT_EDA_EXE = r"C:\Program Files\lceda-pro\lceda-pro.exe"
DEFAULT_CLI_NODE = Path(r"C:\Program Files\lceda-pro\resources\app\cli-node.js")
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"


def _eda_exe() -> str:
    return os.environ.get("EASYBOM_EDA_EXE", DEFAULT_EDA_EXE)


def _cli_node_script() -> Path:
    """定位随 EDA 安装包一起发布的 CLI Node 入口。"""
    override = os.environ.get("EASYBOM_EDA_CLI_NODE")
    if override:
        return Path(override)
    return DEFAULT_CLI_NODE


def _node_exe() -> str:
    """优先使用 PATH 中的 Node；CLI Node 脚本不能用 Python 解释器执行。"""
    override = os.environ.get("EASYBOM_NODE")
    if override:
        return override
    found = shutil.which("node")
    if found:
        return found
    raise RuntimeError("未找到 Node 可执行文件；请安装 Node 或将 node 加入 PATH")


def _detect_endpoint() -> str:
    """读取本机 EDA 本地桥接命名管道，返回 CLI 需要的 endpointName。"""
    if sys.platform != "win32":
        return os.environ.get("EASYBOM_EDA_ENDPOINT", "")
    pipe_root = r"\\.\pipe"
    try:
        pipes = os.listdir(pipe_root)
    except OSError as exc:
        raise RuntimeError(f"无法读取 EDA 管道目录：{exc}") from exc
    for pipe in pipes:
        if pipe.startswith(("JLCEDAPro", "easyeda", "lceda")):
            return pipe
    return os.environ.get("EASYBOM_EDA_ENDPOINT", "")


def _cli_context() -> Dict[str, str]:
    endpoint = _detect_endpoint()
    if not endpoint:
        raise RuntimeError("未发现运行中的 EDA 桥接管道；请先打开嘉立创 EDA 专业版")
    package = Path(_eda_exe()).parent / "resources" / "app" / "package.json"
    version = "0.0.0"
    if package.exists():
        try:
            version = json.loads(package.read_text(encoding="utf-8")).get("version", version)
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "endpointName": endpoint,
        "version": version,
        "identity": {"name": "JLCEDA_Pro", "version": version, "binName": "lceda-pro"},
        "onlineService": "",
        "userDataDir": os.environ.get("EASYBOM_EDA_USER_DATA", ""),
        "entryArgs": [],
        "logPath": "",
    }


def _run_cli(args: List[str], timeout: int = 120) -> Dict[str, Any]:
    """通过本机 Node 执行 EDA CLI 入口，并从最后一行 JSON 读取返回值。"""
    script = _cli_node_script()
    if not script.exists():
        raise RuntimeError(f"EDA CLI 入口不存在：{script}")

    env = os.environ.copy()
    env["LCEDA_CLI_CTX"] = json.dumps(_cli_context(), ensure_ascii=False)
    for node_mode_var in ("ELECTRON_RUN_AS_NODE", "LCEDA_RUN_AS_NODE"):
        env.pop(node_mode_var, None)

    completed = subprocess.run(
        [_node_exe(), str(script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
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
    """只读取工程树中的图页元数据；图页打开和器件读取放到导出阶段，避免 CLI 超时。"""
    last_error: Optional[RuntimeError] = None
    for _ in range(3):
        try:
            value = invoke_script(session_id, "probe_eda_meta.js")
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
    """选择主图页：优先保留主原理图命名，跳过类似 P1/P2 的空白分页。"""
    if not pages:
        raise RuntimeError("工程内没有可读的原理图图页")
    for page in pages:
        name = str(page.get("name") or "").strip().lower()
        if name and not (len(name) <= 3 and name.startswith("p") and name[1:].isdigit()):
            return page
    return pages[0]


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

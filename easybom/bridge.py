"""嘉立创 EDA CLI / .eprj3 工程接入层。

本模块只负责通过本机已安装的 lceda-pro CLI 打开工程、读取图页信息并导出 BOM，
不绕过 EDA 工程数据，也不把预设样例结果当作真实工程输出。

稳定性约定：
- 打开工程前先按路径匹配已有 alive 会话，能复用就不重复开窗口；
- 本次新建的 CLI 会话在导出完成后关闭并销毁 renderer，避免窗口/渲染进程堆积；
- 跨页逐页导出，单页失败只记录到证据，不阻断其余图页；
- 跨页 BOM 先按位号集合去重，再按料号/参数归并，避免同一物料被重复计数。
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .io import load_bom

# 默认使用本机安装路径；允许通过环境变量覆盖，便于更换 EDA 安装目录。
DEFAULT_EDA_EXE = r"C:\Program Files\lceda-pro\lceda-pro.exe"
DEFAULT_CLI_NODE = Path(r"C:\Program Files\lceda-pro\resources\app\cli-node.js")
TOOLS_DIR = Path(__file__).resolve().parent.parent / "tools"

# 跨页导出时每页 CSV 的临时存放目录（位于 output 下，默认不入库）。
DEFAULT_BRIDGE_DIR = Path(__file__).resolve().parent.parent / "output" / ".bridge"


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


def _cli_context() -> Dict[str, Any]:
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


def _norm_path(path: str | Path) -> str:
    """规范化工程路径，用于跨会话匹配；统一斜杠、折叠重复分隔符并转小写。

    说明：这里不调用 ``Path.resolve()``。EDA 工程路径来自 Windows 本机，
    若在 Linux/CI 等非 Windows 平台上直接 resolve，反斜杠不会被识别为
    分隔符，Windows 绝对路径会被误当成相对路径拼上当前工作目录，导致
    同一路径的两种写法归一后不相等。因此只做纯字符串级归一，保证跨平台一致。
    """
    text = str(path).replace("\\", "/")
    # 折叠重复斜杠（含开头/结尾空段），保留盘符冒号本身。
    parts = [part for part in text.split("/") if part != ""]
    return "/".join(parts).lower()


# ---------------------------------------------------------------------------
# 会话管理：复用已有工程会话，用完回收本次新建的 CLI 会话
# ---------------------------------------------------------------------------

def list_sessions() -> List[Dict[str, Any]]:
    """列出当前桥接下的所有会话（origin、path、title、状态）。"""
    value = _run_cli(["session", "list"], timeout=30)
    return list(value) if isinstance(value, list) else []


def find_session_for_project(project_path: str | Path) -> Optional[Dict[str, Any]]:
    """按工程路径匹配仍存活的会话；命中返回会话信息，否则返回 None。"""
    target = _norm_path(project_path)
    for session in list_sessions():
        if session.get("status") != "alive":
            continue
        session_path = session.get("path") or ""
        if session_path and _norm_path(session_path) == target:
            return session
    return None


def close_session(session_id: str, destroy: bool = True) -> Dict[str, Any]:
    """关闭指定会话；destroy=True 时连同窗口 renderer 一并销毁。"""
    return _run_cli(
        ["session", "close", "--session", session_id, "--destroy", str(destroy).lower()],
        timeout=30,
    )


def open_project(project_path: str | Path, headless: bool = False) -> Dict[str, Any]:
    """打开 .eprj3 工程；若已有同路径 alive 会话则直接复用。

    返回值在原 CLI 结果上补充：
    - ``reused``：是否复用了已有会话；
    - ``created_here``：是否由本次调用新建（决定导出后是否回收）。
    """
    existing = find_session_for_project(project_path)
    if existing:
        existing["reused"] = True
        existing["created_here"] = False
        return existing

    project = Path(project_path)
    session = _run_cli([
        "open",
        "--path",
        str(project),
        "--headless",
        str(headless).lower(),
    ])
    session["reused"] = False
    session["created_here"] = True
    return session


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


# ---------------------------------------------------------------------------
# 跨页导出与合并
# ---------------------------------------------------------------------------

def _page_csv_path(work_dir: Path, page: Dict[str, Any]) -> Path:
    """按图页 UUID 生成单页临时 CSV 路径，避免跨页文件名冲突。"""
    uuid = str(page.get("uuid") or "page")
    return work_dir / "pages" / f"{uuid[:8]}.csv"


def _designator_fingerprint(item: Any) -> str:
    """位号集合指纹：位号完全相同的两行视为同一物料，用于跨页去重。"""
    return "|".join(sorted(item.designators))


def _merge_page_items(per_page_items: List[Tuple[Dict[str, Any], List[Any]]]) -> List[Any]:
    """合并多个图页的 BOM 行。

    规则：
    1. 位号集合相同 -> 视为 EDA 重复导出的同一行，保留信息更全的一条，不叠加数量；
    2. 同一图页内的各行互不合并（EDA 导出时已按料号/参数归并好）；
    3. 跨图页且料号/参数+封装相同 -> 归并位号并集，数量相加；
    4. 其余按独立物料保留。
    """
    from collections import defaultdict

    by_fingerprint: Dict[str, Any] = {}
    by_key: Dict[str, List[Any]] = {}

    for _page_meta, items in per_page_items:
        for item in items:
            fingerprint = _designator_fingerprint(item)
            if fingerprint and fingerprint in by_fingerprint:
                # 重复行：保留非空字段更多的那条，避免覆盖已有料号/封装信息。
                kept = by_fingerprint[fingerprint]
                if _filled_count(item) > _filled_count(kept):
                    by_fingerprint[fingerprint] = item
                continue
            if fingerprint:
                by_fingerprint[fingerprint] = item
            by_key.setdefault(item.line_key, []).append(item)

    merged: List[Any] = []
    for group in by_key.values():
        if len(group) == 1:
            merged.append(group[0])
            continue

        # 按来源图页分桶：同页多条保留原样，不强行归并；只有跨页同物料才合并。
        per_source: Dict[str, List[Any]] = defaultdict(list)
        for item in group:
            per_source[item.source_file].append(item)

        if len(per_source) == 1:
            merged.extend(group)
            continue

        first = group[0]
        designators: List[str] = []
        quantity = 0.0
        for item in group:
            designators.extend(item.designators)
            if item.quantity is not None:
                quantity += item.quantity
        first.designators = sorted(set(designators))
        first.quantity = quantity or first.quantity
        merged.append(first)

    merged.sort(key=lambda x: (x.category, x.mpn, x.value, x.designator_text))
    return merged


def _filled_count(item: Any) -> int:
    """统计一行物料中非空关键字段数量，用于重复行取舍。"""
    fields = (item.comment, item.value, item.footprint, item.manufacturer, item.mpn, item.supplier_pn)
    return sum(1 for field in fields if field)


def _write_bom_csv(items: List[Any], output_csv: str | Path) -> None:
    """把合并后的物料行写成 EDA 同结构的 Tab 分隔 CSV（UTF-8 BOM，便于 Excel 打开）。"""
    output = Path(output_csv)
    output.parent.mkdir(parents=True, exist_ok=True)
    headers = ["No.", "Quantity", "Comment", "Designator", "Footprint", "Value",
                "Manufacturer Part", "Manufacturer", "Supplier Part", "Supplier"]
    with output.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh, delimiter="\t")
        writer.writerow(headers)
        for index, item in enumerate(items, start=1):
            writer.writerow([
                index,
                "" if item.quantity is None else int(item.quantity) if float(item.quantity).is_integer() else item.quantity,
                item.comment,
                item.designator_text,
                item.footprint,
                item.value,
                item.mpn,
                item.manufacturer,
                item.supplier_pn,
                "LCSC" if item.supplier_pn else "",
            ])


def export_all_pages_bom(
    session_id: str,
    pages: List[Dict[str, Any]],
    work_dir: str | Path,
) -> Tuple[List[Tuple[Dict[str, Any], List[Any]]], List[Dict[str, Any]]]:
    """逐页导出 BOM 并解析；返回 ``(每页物料, 每页证据)``，单页失败不阻断其余页。"""
    work = Path(work_dir)
    pages_dir = work / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    per_page_items: List[Tuple[Dict[str, Any], List[Any]]] = []
    page_evidence: List[Dict[str, Any]] = []

    for page in pages:
        page_meta = {
            "name": page.get("name", ""),
            "uuid": page.get("uuid", ""),
            "boardName": page.get("boardName", ""),
        }
        csv_path = _page_csv_path(work, page)
        record: Dict[str, Any] = {**page_meta, "status": "pending", "csv": str(csv_path)}
        try:
            result = invoke_script(session_id, "export_bom.js", {
                "pageUuid": page["uuid"],
                "path": str(csv_path),
                "fileName": f"easybom-{page.get('name', 'page')}",
            })
            items = load_bom(csv_path) if csv_path.exists() else []
            record.update({
                "status": "ok",
                "itemCount": len(items),
                "size": result.get("size"),
                "textLength": result.get("textLength"),
            })
            per_page_items.append((page_meta, items))
        except RuntimeError as error:
            record.update({"status": "error", "error": str(error)})
        page_evidence.append(record)

    return per_page_items, page_evidence


def load_project_bom(
    project_path: str | Path,
    output_csv: str | Path,
    headless: bool = False,
    close_after: bool = True,
) -> Tuple[List[Any], Dict[str, Any]]:
    """从 .eprj3 工程遍历全部图页导出 BOM，合并后交给 EasyBOM 解析流程。

    参数:
        close_after: 仅关闭本次新建的 CLI 会话；复用的用户会话保持打开。
    """
    session = open_project(project_path, headless=headless)
    session_id = session["sessionId"]
    evidence: Dict[str, Any] = {
        "sessionId": session_id,
        "reused": session.get("reused", False),
        "origin": session.get("origin", ""),
        "projectPath": str(project_path),
        "pages": [],
        "itemCount": 0,
        "closed": False,
    }

    try:
        wait_ready(session_id, project_path)
        pages = list_pages(session_id)
        if not pages:
            raise RuntimeError("工程内没有可读的原理图图页")

        work_dir = DEFAULT_BRIDGE_DIR / Path(project_path).stem
        per_page_items, page_evidence = export_all_pages_bom(session_id, pages, work_dir)
        evidence["pages"] = page_evidence

        merged = _merge_page_items(per_page_items)
        _write_bom_csv(merged, output_csv)
        items = load_bom(output_csv)
        evidence["itemCount"] = len(items)
    finally:
        # 只回收本次新建的 CLI 会话；用户在 GUI 打开的会话保持不动。
        if close_after and session.get("created_here"):
            try:
                close_session(session_id, destroy=True)
                evidence["closed"] = True
            except RuntimeError:
                evidence["closed"] = False

    return items, evidence


# ---------------------------------------------------------------------------
# 多工程串行编排：逐个加载、单工程失败隔离、证据按工程聚合
# ---------------------------------------------------------------------------

def load_projects_bom(
    project_paths: List[str | Path],
    output_dir: str | Path | None = None,
    loader=None,
) -> Tuple[Dict[str, List[Any]], List[Dict[str, Any]]]:
    """串行加载多个工程的 BOM；单个工程失败只记录证据，不阻断其余工程。

    会话切换由 :func:`load_project_bom` 内部保证：本次新建的 CLI 会话在导出后
    关闭回收，复用的用户会话保持不动；本函数只负责按顺序逐个进入与退出工程，
    避免多开 renderer 堆积。

    参数:
        project_paths: 多个 ``.eprj3`` 工程路径。
        output_dir: 各工程临时 BOM CSV 目录；默认 ``output/.bridge``。
        loader: 可注入回调 ``loader(project_path, out_csv) -> (items, evidence)``；
            默认用 :func:`load_project_bom`。离线测试时传入假回调即可验证编排顺序、
            失败隔离与证据聚合，无需启动 EDA。

    返回:
        results: ``{工程路径: 物料清单}``，仅包含成功工程；
        evidences: 逐工程证据列表，含 ``projectPath`` / ``ok`` / ``itemCount`` /
            ``evidence`` / ``error``，便于汇总报告与复盘。
    """
    loader = loader or load_project_bom
    base = Path(output_dir) if output_dir else DEFAULT_BRIDGE_DIR
    results: Dict[str, List[Any]] = {}
    evidences: List[Dict[str, Any]] = []

    for project in project_paths:
        path = Path(project)
        out_csv = base / path.stem / f"{path.stem}_bom.csv"
        record: Dict[str, Any] = {
            "projectPath": str(project),
            "ok": False,
            "itemCount": 0,
            "evidence": None,
            "error": "",
        }
        try:
            items, evidence = loader(path, out_csv)
            results[str(project)] = items
            record.update({"ok": True, "itemCount": len(items), "evidence": evidence})
        except Exception as error:  # 单工程失败不阻断其余工程
            record["error"] = f"{type(error).__name__}: {error}"
        evidences.append(record)

    return results, evidences

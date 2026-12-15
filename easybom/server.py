"""EasyBOM 本地审计服务。

存在的理由：审计表不该只是文件夹里的一个 md 文件。这里起一个只监听本机的
HTTP 服务，浏览器打开就是可视化审计页，后续 EDA 扩展的 iframe 指向同一个地址
即可在编辑器里弹出同一张表。

接口很小：
- ``GET  /``                 审计页面（单文件 HTML）
- ``GET  /api/health``       健康检查，返回版本与规则集
- ``POST /api/audit``        JSON ``{bomText, name, useAi}`` → 审计结果 JSON
- ``POST /api/audit-file``   body 为文件原始字节，``?name=xxx.csv`` 给文件名

所有审计都在本机跑，文件不出网；只有在勾选「AI 复核」且配置了密钥时才会调用模型。
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from . import ai as ai_adapter
from .io import load_bom
from .model import BomItem
from .rules import (
    AuditIssue,
    audit_items,
    rule_action,
    rule_title,
    ruleset_info,
    summarize_issues,
)
from .server_page import PAGE_HTML

# 只允许这几种后缀写临时文件；其余一律当 CSV 处理，避免路径注入。
_ALLOWED_SUFFIX = {".csv", ".xlsx", ".xls", ".txt", ".tsv"}

MAX_BODY = 32 * 1024 * 1024  # 32MB，够放一块大板的 BOM，也挡住异常请求


def _item_payload(item: BomItem) -> Dict[str, Any]:
    """物料行只回传页面要展示的字段，避免把原始行整包塞给前端。"""
    return {
        "designators": ", ".join(item.designators),
        "comment": item.comment,
        "value": item.value,
        "footprint": item.footprint,
        "mpn": item.mpn,
        "supplier_pn": item.supplier_pn,
        "quantity": item.quantity,
        "category": item.category,
        "row": item.row_number,
    }


def _issue_payload(issue: AuditIssue) -> Dict[str, Any]:
    return {
        "level": issue.level,
        "rule": issue.rule,
        "ruleTitle": rule_title(issue.rule),
        "action": rule_action(issue.rule),
        "designators": issue.designators,
        "message": issue.message,
        "suggestion": issue.suggestion,
        "row": issue.row_number,
    }


def build_payload(
    items: List[BomItem],
    issues: List[AuditIssue],
    source: str,
    use_ai: bool = False,
) -> Dict[str, Any]:
    """把审计结果整理成前端直接可用的结构。"""
    counts = summarize_issues(issues)
    counts["items"] = len(items)
    ai_payload: Dict[str, Any] = {"available": False, "summary": "", "provider": ""}
    if use_ai and issues:
        result = ai_adapter.summarize_issues(issues, source, items)
        ai_payload = {
            "available": bool(result.available),
            "summary": result.summary,
            "provider": result.provider,
            "note": result.note,
        }
    return {
        "source": source,
        "version": __version__,
        "ruleset": ruleset_info(),
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "counts": counts,
        "issues": [_issue_payload(i) for i in issues],
        "items": [_item_payload(i) for i in items],
        "ai": ai_payload,
    }


def audit_bytes(data: bytes, name: str, use_ai: bool = False) -> Dict[str, Any]:
    """按文件字节审计：写临时文件后走与 CLI 完全相同的 load_bom 解析链路。"""
    suffix = Path(name).suffix.lower()
    if suffix not in _ALLOWED_SUFFIX:
        suffix = ".csv"
    with tempfile.TemporaryDirectory(prefix="easybom-") as tmp:
        path = Path(tmp) / ("upload" + suffix)
        path.write_bytes(data)
        items = load_bom(path)
        for item in items:
            # 临时路径没有信息量，报告里显示用户上传的文件名更有用
            item.source_file = name
        issues = audit_items(items)
    return build_payload(items, issues, name, use_ai)


def audit_text(text: str, name: str = "粘贴的BOM", use_ai: bool = False) -> Dict[str, Any]:
    return audit_bytes(text.encode("utf-8"), name or "粘贴的BOM.csv", use_ai)


def render_page() -> str:
    return PAGE_HTML.replace("__VERSION__", __version__).replace("__RULESET__", ruleset_info())


def render_page_with_data(payload: Dict[str, Any]) -> str:
    """生成自带结果的静态页面：不连服务、双击就能看，方便发给别人或放进交付物。"""
    page = render_page()
    # 结果用 <script> 内联；转义 </ 防止 JSON 里的字符串提前闭合脚本标签
    data_js = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    inject = f"<script>window.__EASY_DATA__ = {data_js};</script>\n"
    return page.replace("<div id=\"toast\"></div>", "<div id=\"toast\"></div>\n" + inject, 1)


class EasyBOMHandler(BaseHTTPRequestHandler):
    server_version = "EasyBOM/" + __version__
    # 页面由本机服务提供，EDA 扩展的 iframe 跨源访问也要放行
    _cors = {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # 默认日志太吵：只留一行简短访问记录，方便排查扩展调用是否打到服务上
        print(f"[easybom] {self.address_string()} {fmt % args}", flush=True)

    # ---- 基础响应 ----
    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in self._cors.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: Dict[str, Any]) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, code: int, message: str) -> None:
        self._json(code, {"error": message})

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        if length > MAX_BODY:
            raise ValueError("文件过大（上限 32MB）")
        return self.rfile.read(length)

    # ---- 路由 ----
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        for key, value in self._cors.items():
            self.send_header(key, value)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, render_page().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "version": __version__, "ruleset": ruleset_info()})
            return
        self._error(404, "未知路径：" + path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/audit":
                body = self._read_body()
                if not body:
                    self._error(400, "请求体为空")
                    return
                try:
                    req = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                text = (req.get("bomText") or "").strip()
                if not text:
                    self._error(400, "bomText 为空")
                    return
                payload = audit_text(text, req.get("name") or "粘贴的BOM", bool(req.get("useAi")))
                self._json(200, payload)
                return

            if parsed.path == "/api/audit-file":
                query = parse_qs(parsed.query)
                name = unquote((query.get("name") or ["upload.csv"])[0])
                use_ai = (query.get("ai") or ["0"])[0] in ("1", "true", "yes")
                data = self._read_body()
                if not data:
                    self._error(400, "文件内容为空")
                    return
                payload = audit_bytes(data, name, use_ai)
                self._json(200, payload)
                return

            self._error(404, "未知路径：" + parsed.path)
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception as exc:  # 兜底：把异常写回页面，不要静默断开
            self._error(500, f"审计失败：{exc}")


def make_server(host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    """构造服务实例；port=0 时由系统分配（测试用）。"""
    return ThreadingHTTPServer((host, port), EasyBOMHandler)


def serve(host: str = "127.0.0.1", port: int = 8787, open_browser: bool = True) -> None:
    """阻塞式启动服务；Ctrl+C 结束。"""
    httpd = make_server(host, port)
    actual = httpd.server_address[1]
    url = f"http://{host}:{actual}/"
    print(f"EasyBOM 审计台已启动：{url}", flush=True)
    print("按 Ctrl+C 停止。", flush=True)
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。", flush=True)
    finally:
        httpd.server_close()


def serve_in_thread(host: str = "127.0.0.1", port: int = 0) -> Tuple[ThreadingHTTPServer, str]:
    """测试用：后台线程起服务，返回 (httpd, base_url)。"""
    httpd = make_server(host, port)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    # 等端口真正可用，避免测试里第一次请求打空
    for _ in range(50):
        if httpd.server_address:
            break
        time.sleep(0.02)
    return httpd, f"http://{host}:{httpd.server_address[1]}"
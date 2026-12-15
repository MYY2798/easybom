"""EasyBOM 本地审计服务。

存在的理由：审计表不该只是文件夹里的一个 md 文件。这里起一个只监听本机的
HTTP 服务，浏览器打开就是可视化审计页，后续 EDA 扩展的 iframe 指向同一个地址
即可在编辑器里弹出同一张表。

接口很小：
- ``GET  /``                    审计页面（单文件 HTML）
- ``GET  /api/health``          健康检查，返回版本与规则集
- ``POST /api/audit``           JSON ``{bomText, name, mode}`` → 审计结果 JSON
- ``POST /api/audit-file``      body 为文件原始字节，``?name=xxx.csv&mode=api``
- ``GET  /api/latest``          最近一次审计结果（EDA 扩展先发 BOM、再弹页面用）
- ``POST /api/mode``            切换审计模式并重算 AI 部分 ``{mode}``
- ``POST /api/parse``           把网页版模型的回复贴回来，解析成八列表 ``{text}``
- ``POST /api/order-url``       扩展把「元件下单页 URL」交给页面 ``{url}``
- ``GET  /api/export/bom.csv``  导出下单用 BOM（同料合并、按位号排序）

三档模式的取舍（页面可选）：
- ``offline``：只跑 32 条离线规则，零联网、零费用、结论可复现；
- ``paste``：规则跑完后生成一段提示词，用户贴到 DeepSeek/豆包网页版，再把回复贴回来解析，
  不产生 API 费用，也不需要密钥；
- ``api``：带用户自己的 Key 直接调用，按批切片，适合上百条问题的大工程。

所有审计都在本机跑，文件不出网；只有 ``api`` 模式会调用模型，``paste`` 模式只生成文本。
"""

from __future__ import annotations

import json
import os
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

# 最近一次审计的会话：EDA 扩展「先发 BOM、再弹 iframe」需要一个进程内中转站，
# 否则页面拿不到工程 BOM（iframe 与扩展不在同一个 JS 上下文，没法直接传值）。
_LOCK = threading.Lock()
_SESSION: Dict[str, Any] = {
    "name": "",
    "items": [],
    "issues": [],
    "payload": None,
    "order_url": "",
}


def _normalize_mode(value: Any) -> str:
    """把历史参数 ``useAi`` 与新参数 ``mode`` 统一成三档之一。

    老调用方（CLI、旧页面、测试）传 True/False，新调用方传字符串；这里不抛错，
    无法识别的值一律退回离线，保证「宁可少调模型，也不静默花钱」。
    """
    if value is True:
        return ai_adapter.MODE_API
    if isinstance(value, str) and value in ai_adapter.MODES:
        return value
    return ai_adapter.MODE_OFFLINE


def _store_session(name: str, items: List[BomItem], issues: List[AuditIssue],
                   payload: Dict[str, Any]) -> None:
    with _LOCK:
        _SESSION.update({"name": name, "items": items, "issues": issues, "payload": payload})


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
    mode: Any = ai_adapter.MODE_OFFLINE,
    batch_size: int = 40,
    max_batches: int = 12,
) -> Dict[str, Any]:
    """把审计结果整理成前端直接可用的结构。

    ``mode`` 决定 AI 部分怎么来：离线留空、粘贴只给提示词、联网按批调用模型。
    规则结果三条路径完全一致，切模式不会改变 Error/Warning/Info 的条数。
    """
    resolved = _normalize_mode(mode)
    counts = summarize_issues(issues)
    counts["items"] = len(items)
    ai_payload: Dict[str, Any] = {
        "mode": resolved,
        "modeLabel": ai_adapter.MODE_LABEL[resolved],
        "available": False,
        "summary": "",
        "provider": "",
        "rows": [],
        "prompt": "",
        "cost": {},
        "note": "",
        "elapsed": 0.0,
    }

    if issues and resolved == ai_adapter.MODE_PASTE:
        # 粘贴模式不调用任何模型：把要贴的提示词和预估费用一起给页面
        prompt = ai_adapter.build_prompt_pack(issues, source, items)
        cost = ai_adapter.estimate_cost(len(prompt))
        # 本机确实不花钱；token 是网页版平台在承担，这里不能报成用户费用
        cost["yuan"] = 0.0
        cost["baseline"] = "网页版粘贴回填：本机不产生 API 费用（token 由平台承担）"
        ai_payload.update({
            "prompt": prompt,
            "cost": cost,
            "note": "把下面这段贴到 DeepSeek 网页版，再把回复整段贴回来解析；本机不产生任何 API 费用。",
        })

    elif issues and resolved == ai_adapter.MODE_API:
        def _progress(done: int, total: int) -> None:
            print(f"[easybom] AI 复核进度 {done}/{total} 批", flush=True)

        started = time.time()
        result = ai_adapter.summarize_batched(
            issues, source, items,
            batch_size=batch_size, max_batches=max_batches, progress=_progress,
        )
        ai_payload.update({
            "available": bool(result.available),
            "summary": result.summary,
            "provider": result.provider,
            "rows": ai_adapter.parse_audit_table(result.summary),
            "note": result.note or result.error,
            "elapsed": round(time.time() - started, 1),
            "cost": ai_adapter.estimate_cost(len(ai_adapter.build_prompt_pack(issues, source, items)),
                                            len(result.summary)),
        })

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


def audit_bytes(data: bytes, name: str, mode: Any = ai_adapter.MODE_OFFLINE,
                batch_size: int = 40, max_batches: int = 12) -> Dict[str, Any]:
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
    payload = build_payload(items, issues, name, mode, batch_size, max_batches)
    _store_session(name, items, issues, payload)
    return payload


def audit_text(text: str, name: str = "粘贴的BOM", mode: Any = ai_adapter.MODE_OFFLINE,
               batch_size: int = 40, max_batches: int = 12) -> Dict[str, Any]:
    return audit_bytes(text.encode("utf-8"), name or "粘贴的BOM.csv", mode, batch_size, max_batches)


def latest_payload() -> Optional[Dict[str, Any]]:
    """最近一次审计结果；扩展刚发完 BOM、iframe 立刻来取的就是它。"""
    with _LOCK:
        return _SESSION.get("payload")


def set_order_url(url: str) -> None:
    with _LOCK:
        _SESSION["order_url"] = url


def get_order_url() -> str:
    with _LOCK:
        return _SESSION.get("order_url") or ""


def _download_dir() -> Path:
    """导出文件的落地目录：默认系统「下载」，可用 EASYBOM_DOWNLOAD_DIR 覆盖（测试用）。"""
    override = os.getenv("EASYBOM_DOWNLOAD_DIR", "").strip()
    return Path(override) if override else Path.home() / "Downloads"


def save_download(name: str, text: str) -> str:
    """把导出内容写到本机下载目录，返回落盘的绝对路径。

    为什么不用页面里的 ``a.download``：在 EDA 的 iframe 里浏览器的下载权限被收走，
    点「导出」只会在下载目录留下一个没名字的 ``*.tmp``，用户拿不到文件
    （2026-12-16 在 V4.1.128 实测）。改成由本机服务写盘，路径直接回显给用户。
    """
    allowed = {".csv", ".md", ".txt", ".json", ".html"}
    base = Path(str(name or "easybom-export.txt").replace("\\", "/")).name or "easybom-export.txt"
    if Path(base).suffix.lower() not in allowed:
        base += ".txt"

    folder = _download_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / base
    if target.exists():  # 不覆盖同名文件，让用户能看出这是第几次导出
        stem, suffix = target.stem, target.suffix
        for index in range(2, 100):
            candidate = folder / f"{stem}-{index}{suffix}"
            if not candidate.exists():
                target = candidate
                break

    data = str(text or "")
    # CSV 的 BOM 由前端提前写好，这里统一按 utf-8 落盘，避免出现两个 BOM；
    # newline="" 关掉换行转换，否则 Windows 上 \r\n 会被写成 \r\r\n
    target.write_text(data, encoding="utf-8", newline="")
    return str(target)


def order_bom_csv() -> str:
    """导出下单用 BOM：只留采购要看的列，同料合并，位号按自然序。

    用途不是替代 EDA 自己的导出，而是「审计完之后直接拿去下单」的那一份：
    只包含真正要贴的料，位号已排序，方便和立创商城下单页逐行核对。
    """
    with _LOCK:
        items = list(_SESSION.get("items") or [])
    if not items:
        return ""

    def _ref_key(text: str) -> Tuple[str, int]:
        # R10 排在 R9 后面：按字母前缀 + 数字排序，避免字符串排序把 R10 插到 R2 前
        head = text.rstrip("0123456789")
        tail = text[len(head):]
        return (head, int(tail) if tail.isdigit() else 0)

    def _cell(value: Any) -> str:
        text = "" if value is None else str(value)
        return '"' + text.replace('"', '""') + '"' if any(c in text for c in ',"\n') else text

    header = ["Comment", "Designator", "Footprint", "Quantity", "Manufacturer Part", "Supplier Part", "Category"]
    lines = [",".join(header)]
    for item in items:
        refs = sorted(item.designators, key=_ref_key)
        lines.append(",".join([
            _cell(item.comment or item.value or ""),
            _cell(" ".join(refs)),
            _cell(item.footprint or ""),
            _cell(item.quantity if item.quantity is not None else len(refs)),
            _cell(item.mpn or ""),
            _cell(item.supplier_pn or ""),
            _cell(item.category or ""),
        ]))
    return "\ufeff" + "\r\n".join(lines)


def rerun_mode(mode: Any, batch_size: int = 40, max_batches: int = 12) -> Dict[str, Any]:
    """不重新解析 BOM，只按新模式重算 AI 部分（切三档模式用）。

    返回新的 payload 并写回会话；没有会话时报错，让页面提示「先做一次审计」。
    """
    with _LOCK:
        items = list(_SESSION.get("items") or [])
        issues = list(_SESSION.get("issues") or [])
        name = _SESSION.get("name") or ""
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    payload = build_payload(items, issues, name, mode, batch_size, max_batches)
    _store_session(name, items, issues, payload)
    return payload


def apply_pasted_reply(text: str) -> Dict[str, Any]:
    """把用户贴回来的模型回复解析成八列表，挂到当前会话结果上。

    解析不到表格就明确报错，不要用一段空表和稀泥——用户会以为模型没给结论。
    """
    rows = ai_adapter.parse_audit_table(text)
    if not rows:
        raise ValueError("没在这段文本里找到八列表格，请确认贴回的是模型回复的正文（含表头）")
    with _LOCK:
        payload = _SESSION.get("payload")
        if not payload:
            raise ValueError("还没有审计结果，请先审计一次 BOM")
        payload = json.loads(json.dumps(payload))
        payload["ai"] = {
            **(payload.get("ai") or {}),
            "mode": ai_adapter.MODE_PASTE,
            "modeLabel": ai_adapter.MODE_LABEL[ai_adapter.MODE_PASTE],
            "available": True,
            "provider": "网页版模型（用户粘贴回填）",
            "summary": text.strip(),
            "rows": rows,
            "cost": {"tokensIn": 0, "tokensOut": 0, "yuan": 0.0,
                     "baseline": "网页版粘贴回填，不产生 API 费用"},
            "note": f"已解析 {len(rows)} 行；结论来自用户粘贴的网页版模型回复。",
        }
        _SESSION["payload"] = payload
    return payload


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
    # 页面由本机服务提供；EDA 桌面端的渲染进程是 https://client，属于跨源访问，要放行。
    # 只放行这几个来源，别用 "*"：否则任意网页都能 fetch 本机的 /api/latest 读走你的 BOM。
    _ALLOWED_ORIGINS = ("https://client", "https://pro.lceda.cn", "https://easyeda.com")
    _ALLOWED_LOCAL_HOSTS = ("127.0.0.1", "localhost")

    def _cors_headers(self) -> Dict[str, str]:
        headers = {
            "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            # Chrome 的私有网络访问（PNA）策略：EDA 渲染进程是 https origin，
            # 请求 127.0.0.1 属于「公网→本地网络」，预检里没有这个头就会被直接拦掉，
            # 表现为扩展里 fetch 一直失败、但浏览器直接打开页面却正常。
            "Access-Control-Allow-Private-Network": "true",
            "Vary": "Origin",
        }
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:  # 同源请求（直接打开 127.0.0.1:8787）不需要头
            return headers
        allowed = origin.startswith(self._ALLOWED_ORIGINS)
        if not allowed:
            try:
                allowed = (urlparse(origin).hostname or "") in self._ALLOWED_LOCAL_HOSTS
            except ValueError:
                allowed = False
        if allowed:
            headers["Access-Control-Allow-Origin"] = origin
        return headers

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # 默认日志太吵：只留一行简短访问记录，方便排查扩展调用是否打到服务上
        print(f"[easybom] {self.address_string()} {fmt % args}", flush=True)

    # ---- 基础响应 ----
    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, payload: Dict[str, Any]) -> None:
        self._send(code, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, code: int, message: str) -> None:
        self._json(code, {"error": message})

    def _read_body(self) -> bytes:
        length = self.headers.get("Content-Length")
        if length is not None:
            size = int(length or 0)
            if size <= 0:
                return b""
            if size > MAX_BODY:
                raise ValueError("文件过大（上限 32MB）")
            return self.rfile.read(size)
        # 没有 Content-Length 但声明了 chunked：EDA 的渲染进程里 fetch 大 body 时会这样发，
        # 之前直接返回 b"" 导致「请求体为空」——按 chunk 自己拼一遍。
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            parts: List[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline(65536).strip()
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if size == 0:
                    self.rfile.readline(65536)  # 末尾的空行
                    break
                total += size
                if total > MAX_BODY:
                    raise ValueError("文件过大（上限 32MB）")
                parts.append(self.rfile.read(size))
                self.rfile.readline(2)  # 该 chunk 的 CRLF
            return b"".join(parts)
        return b""

    # ---- 路由 ----
    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, render_page().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "version": __version__, "ruleset": ruleset_info(),
                             "modes": list(ai_adapter.MODES)})
            return
        if path == "/api/latest":
            payload = latest_payload()
            if not payload:
                self._json(404, {"error": "还没有审计结果"})
                return
            self._json(200, payload)
            return
        if path == "/api/order-url":
            self._json(200, {"url": get_order_url()})
            return
        if path == "/api/export/bom.csv":
            csv_text = order_bom_csv()
            if not csv_text:
                self._json(404, {"error": "还没有审计结果，无法导出下单 BOM"})
                return
            self._send(200, csv_text.encode("utf-8"), "text/csv; charset=utf-8")
            return
        self._error(404, "未知路径：" + path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        try:
            if parsed.path == "/api/audit":
                body = self._read_body()
                if not body:
                    # 排障用：ECHarts/EDA 的 iframe 里 fetch 有时是 chunked 上传、没有 Content-Length，
                    # 只把头部打出来，方便判断是「没发」还是「发了但长度没声明」。
                    print("[easybom] 空请求体，头部：" + repr(dict(self.headers)), flush=True)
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
                payload = audit_text(
                    text,
                    req.get("name") or "粘贴的BOM",
                    req.get("mode") if req.get("mode") is not None else bool(req.get("useAi")),
                )
                self._json(200, payload)
                return

            if parsed.path == "/api/audit-file":
                name = unquote((query.get("name") or ["upload.csv"])[0])
                raw_mode = (query.get("mode") or [""])[0]
                if not raw_mode:
                    raw_mode = (query.get("ai") or ["0"])[0] in ("1", "true", "yes")
                data = self._read_body()
                if not data:
                    self._error(400, "文件内容为空")
                    return
                payload = audit_bytes(data, name, raw_mode)
                self._json(200, payload)
                return

            if parsed.path == "/api/mode":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, rerun_mode(req.get("mode")))
                return

            if parsed.path == "/api/parse":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, apply_pasted_reply(req.get("text") or ""))
                return

            if parsed.path == "/api/order-url":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                set_order_url(str(req.get("url") or ""))
                self._json(200, {"ok": True})
                return

            if parsed.path == "/api/save":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                path = save_download(str(req.get("name") or ""), str(req.get("text") or ""))
                self._json(200, {"path": path})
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
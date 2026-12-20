"""EasyBOM 本地审计服务。

存在的理由：审计表不该只是文件夹里的一个 md 文件。这里起一个只监听本机的
HTTP 服务，浏览器打开就是可视化审计页，后续 EDA 扩展的 iframe 指向同一个地址
即可在编辑器里弹出同一张表。

接口很小：
- ``GET  /``                    审计页面（单文件 HTML）
- ``GET  /api/health``          健康检查，返回版本与规则集
- ``POST /api/audit``           JSON ``{bomText, name, mode, lcsc}`` → 审计结果 JSON
- ``POST /api/audit-file``      body 为文件原始字节，``?name=xxx.csv&mode=api``
- ``POST /api/cpl-check``       上传 CPL 坐标文件，对照当前 BOM 审计结果做位号/应贴/坐标字段核对
- ``POST /api/verify``          v0.6 采购料号参数交叉核对（本地参数目录 JSON + 可选要求参数）
- ``GET  /api/verification/latest`` 最近一次参数核对结果
- ``GET  /api/evidence/<id>``   按证据编号取回单条参数核对证据
- ``GET  /api/latest``          最近一次审计结果（EDA 扩展先发 BOM、再弹页面用）
- ``POST /api/mode``            切换审计模式并重算 AI 部分 ``{mode}``
- ``POST /api/supply``          开关供应链校验（立创商城实时查询）并重算 ``{enabled}``
- ``POST /api/ai/web``          模式②：自动驱动 DeepSeek 网页版并生成 AI 审计表
- ``POST /api/parse``           兼容旧接口：解析用户贴回来的网页版模型回复 ``{text}``
- ``POST /api/order-url``       扩展把「元件下单页 URL」交给页面 ``{url}``
- ``GET  /api/export/bom.csv``  导出下单用 BOM（同料合并、按位号排序）
- ``GET  /api/export/fix-record.json`` 导出修复修改记录 JSON
- ``GET/POST /api/feedback``    问题清单人工标注（确认问题/误报/设计允许/稍后处理）与导出记录

三档模式的取舍（页面可选）：
- ``offline``：只跑离线规则（不联网、零费用、结论可复现）；
- ``paste``：规则跑完后自动驱动本机浏览器里的 DeepSeek 网页版做复核并抓回八列表，
  不产生 API 费用、不需要 API Key（首次登录一次 DeepSeek 网页版即可）；
- ``api``：带用户自己的 Key 直接调用，按批切片，适合上百条问题的大工程。

所有审计都在本机跑，文件不出本地；只有 ``paste``（送进用户自己的 DeepSeek 网页对话）
与 ``api``（用 Key 调模型）会联网。
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import os
import socket
import tempfile
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse
from uuid import uuid4

from . import __version__
from . import ai as ai_adapter
from . import userconfig
from .diff import diff_items
from .fixplan import (
    _items_to_csv,
    apply_fix_plan,
    build_fix_plan,
    fix_change_record,
    fixed_bom_csv,
    undo_fix_items,
    undo_preview,
)
from .rulepack import RulePackError, describe_pack, load_rule_pack
from .io import load_bom
from .model import BomItem
from .rules import (
    RULESET_LEVELS,
    RULESET_VERSION,
    AuditIssue,
    audit_items,
    rule_action,
    rule_title,
    ruleset_info,
    summarize_issues,
)
from .production_policy import parse_manual_review_approved
from .server_page import PAGE_HTML
from .supplier import collect_part_numbers
from .instances import (
    build_instance_index,
    compare_snapshots,
    compute_issue_statuses,
    detect_changes,
    index_projection,
    normalize_snapshot,
    quick_recheck,
    summarize_changes_for_ui,
)
from .consistency import (
    CONSISTENCY_RULES,
    check_consistency,
    consistency_markdown,
    parse_cpl_bytes,
    parse_pcb_export_bytes,
    values_equivalent,
)
from .cpl import _packages_compatible
from .preflight import PREFLIGHT_PROFILES, preflight_bom, preflight_markdown
from .eda_basis import EDA_SNAPSHOT_SCHEMA_VERSION

# 只允许这几种后缀写临时文件；其余一律当 CSV 处理，避免路径注入。
_ALLOWED_SUFFIX = {".csv", ".xlsx", ".xls", ".txt", ".tsv"}

MAX_BODY = 32 * 1024 * 1024  # 32MB，够放一块大板的 BOM，也挡住异常请求

# 审计会话：EDA 扩展「先发 BOM、再弹 iframe」需要一个进程内中转站，
# 否则页面拿不到工程 BOM（iframe 与扩展不在同一个 JS 上下文，没法直接传值）。
#
# 按「工程/BOM 名」分桶：改版场景是同一个工程先后审两次，要能取到上一次的结果做对比；
# 单个全局槽位会让第二个工程把第一个的历史直接覆盖掉。
# RLock：_current() 自己也会加锁，调用方常在外层 already 持锁（rerun/导出/diff），用普通 Lock 会自锁
_LOCK = threading.RLock()
_SESSIONS: Dict[str, Dict[str, Any]] = {}
# v0.5.3：审计结果带 auditId；请求头 X-EasyBOM-Audit-Id 可绑定到具体审计会话，
# 避免同一浏览器多标签页同时审两块板时互相覆盖「当前结果」。
_AUDIT_SESSIONS: Dict[str, Dict[str, Any]] = {}
_REQ = threading.local()
_HISTORY: Dict[str, List[Dict[str, Any]]] = {}
_HISTORY_LIMIT = 3
_CURRENT: Dict[str, str] = {"key": ""}
_ORDER_URL = ""
# v0.6 参数核对结果：按 verificationId 暂存最近 5 次，页面刷新后可用 /api/verification/latest 找回
_VERIFY_RESULTS: Dict[str, Dict[str, Any]] = {}
_VERIFY_LATEST: Dict[str, str] = {}
_VERIFY_SEQ = 0


def _session_key(name: str) -> str:
    return (name or "当前工程").strip() or "当前工程"


# ---------------------------------------------------------------------------
# v0.6.7 第五轮 P2-01：非敏感构建信息（供页面显示连接地址/构建版本，不暴露路径/环境变量）
# ---------------------------------------------------------------------------
TARGET_VERSION = "0.6.7"
BUILD_TYPE = "rc1"


def _git_commit_short() -> str:
    """本地读取当前仓库 HEAD 短 SHA；读不到返回空串（不抛错、不暴露路径）。"""
    try:
        root = Path(__file__).resolve().parents[1]
        git_dir = root / ".git"
        if git_dir.is_file():
            text = git_dir.read_text(encoding="utf-8").strip()
            if not text.startswith("gitdir:"):
                return ""
            git_dir = (root / text.split(":", 1)[1].strip()).resolve()
        head_file = git_dir / "HEAD"
        if not head_file.exists():
            return ""
        head = head_file.read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.split(" ", 1)[1].strip()
            ref_file = git_dir / ref
            if ref_file.exists():
                return ref_file.read_text(encoding="utf-8").strip()[:12]
            packed = git_dir / "packed-refs"
            if packed.exists():
                for line in packed.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.strip().split(" ")
                    if len(parts) == 2 and parts[1] == ref:
                        return parts[0][:12]
            return ""
        return head[:12] if len(head) >= 7 else ""
    except Exception:
        return ""


def build_info() -> Dict[str, Any]:
    return {
        "product": "EasyBOM",
        "version": __version__,
        "targetVersion": TARGET_VERSION,
        "displayVersion": f"v{TARGET_VERSION}" if BUILD_TYPE in {"", "release", "rc1"} else f"v{TARGET_VERSION}-{BUILD_TYPE}",
        "buildType": BUILD_TYPE,
        "gitCommit": _git_commit_short(),
        "apiVersion": 1,
        "snapshotSchemaVersion": EDA_SNAPSHOT_SCHEMA_VERSION,
    }


def _active_entry() -> Optional[Dict[str, Any]]:
    req_audit = str(getattr(_REQ, "audit_id", "") or "").strip()
    if req_audit:
        entry = _AUDIT_SESSIONS.get(req_audit)
        if entry is not None:
            return entry
    return _SESSIONS.get(_CURRENT.get("key", ""))


def _current() -> Dict[str, Any]:
    with _LOCK:
        return dict(_active_entry() or {})


def _current_ref() -> Dict[str, Any]:
    """返回当前会话存储对象本身（用于写操作）；_current() 只返回浅拷贝供读取。"""
    with _LOCK:
        return _active_entry() or {}


def _filter_issues(issues: List[AuditIssue]) -> List[AuditIssue]:
    """按用户配置的「停用规则」过滤；没配就原样返回。"""
    disabled = set(userconfig.disabled_rules())
    if not disabled:
        return issues
    return [issue for issue in issues if issue.rule not in disabled]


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


def _truthy(value: Any) -> bool:
    """开关参数兼容 JSON 布尔、0/1、以及 query 里的 "1"/"true"/"yes" 字符串。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _store_session(name: str, items: List[BomItem], issues: List[AuditIssue],
                   payload: Dict[str, Any], text: str = "",
                   supply: Optional[Dict[str, Any]] = None, lcsc: bool = False,
                   rule_pack: str = "", context: Optional[Dict[str, Any]] = None) -> str:
    key = _session_key(name)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    audit_id = "A-" + hashlib.sha1(
        f"{key}|{stamp}|{time.time_ns()}".encode("utf-8")
    ).hexdigest()[:10].upper()
    with _LOCK:
        base_snapshot = normalize_snapshot({
            "projectName": str((context or {}).get("projectName") or key),
            "projectId": str((context or {}).get("projectId") or ""),
            "variant": str((context or {}).get("variant") or "STANDARD"),
            "revision": str((context or {}).get("revision") or ""),
            "source": "context",
            "boards": (context or {}).get("boards") if isinstance((context or {}).get("boards"), list) else [],
        })
        instance_index = build_instance_index(items, base_snapshot)
        empty_change = detect_changes(None, instance_index)
        empty_change["changed"] = False
        current_payload_issues = [_issue_payload(i) for i in issues]
        issue_statuses = compute_issue_statuses([], current_payload_issues, stale=False)
        original_text = str(text or "")
        original_version = _make_version_meta(items, original_text, "original", source=str(key))
        entry = {
            "name": key,
            "auditId": audit_id,
            "context": dict(context or {}),
            "items": list(items),
            "workingItems": list(items),
            "originalItems": copy.deepcopy(items),
            "issues": issues,
            "payload": payload,
            "text": text,
            "originalText": original_text,
            "originalVersion": original_version,
            "workingVersion": dict(original_version),
            "versionHistory": [original_version],
            "issuesStale": False,
            "parameterVerificationStale": False,
            # 当前会话最近一次参数核对结果；修复/撤销/新 BOM 后置空并标记失效
            "lastVerificationId": "",
            "verificationInvalidated": False,
            "supply": dict(supply or {}),
            "lcsc": bool(lcsc),
            "rule_pack": str(rule_pack or ""),
            "feedback": {},
            "fixHistory": [],
            "lastFix": None,
            "lastUndo": None,
            "effectiveChangeRecord": None,
            "at": stamp,
            # v0.6.2：工程快照 / 统一实例索引 / 变化同步 / 问题生命周期状态
            "projectSnapshot": base_snapshot,
            "instanceIndex": instance_index,
            "changeReport": empty_change,
            "stale": False,
            "waivedIssues": {},
            "previousIssues": [],
            "issueStatuses": issue_statuses,
            # v0.6.3：多源工程一致性最近一次联合检查结果（按审计会话隔离）
            "consistencyResult": None,
            # v0.6.4：打样前一键检查结果（按审计会话隔离）
            "preflightResult": None,
            # v0.6.7 第五轮 P0-03：单一活动 CPL 状态（pickCpl / consCpl / 预检 / 打包共用）
            "activeCpl": None,
        }
        _SESSIONS[key] = entry
        _AUDIT_SESSIONS[audit_id] = entry
        payload["auditId"] = audit_id
        payload["context"] = dict(context or {})
        payload["project"] = _project_payload(entry)
        try:
            if isinstance(payload.get("fix"), dict):
                payload["fix"]["auditId"] = audit_id
        except Exception:
            pass
        history = _HISTORY.setdefault(key, [])
        history.append({"name": key, "items": items, "issues": list(issues),
                        "text": text, "at": stamp})
        del history[:-_HISTORY_LIMIT]  # 只留最近几次，够做改版对比就行
        _CURRENT["key"] = key
    return audit_id


def _project_payload(entry: Dict[str, Any]) -> Dict[str, Any]:
    """v0.6.2：页面/接口共用的工程上下文摘要。"""
    index = entry.get("instanceIndex") or {}
    snapshot = entry.get("projectSnapshot") or {}
    report = entry.get("changeReport") or {}
    statuses = entry.get("issueStatuses") or {}
    return {
        "projectName": index.get("projectName") or snapshot.get("projectName") or entry.get("name") or "",
        "projectId": index.get("projectId") or snapshot.get("projectId") or "",
        "variant": index.get("variant") or snapshot.get("variant") or "STANDARD",
        "revision": index.get("revision") or snapshot.get("revision") or "",
        "snapshotDigest": index.get("snapshotDigest") or snapshot.get("digest") or "",
        "snapshotSource": snapshot.get("source") or "",
        "boardNames": [str(b.get("name") or b.get("boardId") or "") for b in (snapshot.get("boards") or [])
                       if isinstance(b, dict) and (b.get("name") or b.get("boardId"))],
        "stale": bool(entry.get("stale")),
        "instanceSummary": index.get("summary") or {},
        "changeReport": report,
        "changeSummary": summarize_changes_for_ui(report),
        "issueStatusCounts": statuses.get("counts") or {},
        "issueStatuses": statuses.get("statuses") or {},
        "waivedCount": len(entry.get("waivedIssues") or {}),
    }


def _snapshot_component_count(snapshot: Optional[Dict[str, Any]]) -> int:
    total = 0
    for board in (snapshot or {}).get("boards") or []:
        for page in board.get("pages") or []:
            total += len(page.get("components") or [])
        total += len((board.get("pcb") or {}).get("components") or [])
    return total


def _active_session_or_error() -> Dict[str, Any]:
    entry = _active_entry()
    if not entry:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    return entry


# ---------------------------------------------------------------------------
# v0.6.7：BOM 版本统一（原始 / 工作 / 交付）与衍生结果失效
# ---------------------------------------------------------------------------

def _items_source_hash(items: Any) -> str:
    payload = json.dumps(
        [getattr(it, "raw", None) or vars(it) for it in (items or [])],
        ensure_ascii=False, sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _text_bom_hash(text: str) -> str:
    return hashlib.sha256(str(text or "").strip().encode("utf-8")).hexdigest()[:16]


def _items_content_hash(items: Any) -> str:
    """v0.6.7 第四轮评审任务 04：基于有效 BOM 字段的内容摘要。

    旧 ``_items_source_hash`` 在解析后优先哈希原始 ``raw`` 行，而数量规范化修复
    （``2 个`` → ``2``）不改 raw 行，导致修复前后来源哈希可能相同；旧 bomText 会借
    这个哈希被当成当前工作版本。这里改为哈希真正参与下游计算/导出的字段，并把
    ``quantity_raw`` 纳入，确保“2 个”和“2”不会被当成同一份有效版本的文本。
    """
    rows: List[Dict[str, Any]] = []
    for it in items or []:
        qty = getattr(it, "quantity", None)
        try:
            qty_val = None if qty is None else float(qty)
        except (TypeError, ValueError):
            qty_val = None
        rows.append({
            "designators": [str(d).strip().upper() for d in (getattr(it, "designators", None) or [])],
            "comment": str(getattr(it, "comment", "") or "").strip(),
            "value": str(getattr(it, "value", "") or "").strip(),
            "footprint": str(getattr(it, "footprint", "") or "").strip(),
            "manufacturer": str(getattr(it, "manufacturer", "") or "").strip(),
            "mpn": str(getattr(it, "mpn", "") or "").strip(),
            "supplier_pn": str(getattr(it, "supplier_pn", "") or "").strip(),
            "quantity": qty_val,
            "quantity_raw": str(getattr(it, "quantity_raw", "") or "").strip(),
            "category": str(getattr(it, "category", "") or "").strip(),
            "assembly_status": str(getattr(it, "assembly_status", "") or "").strip().lower(),
            "alternative": str(getattr(it, "alternative", "") or "").strip(),
        })
    payload = json.dumps(rows, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _make_version_meta(items: Any, csv_text: str, kind: str, *,
                       parent_version_id: str = "", source: str = "",
                       record_id: str = "") -> Dict[str, Any]:
    canonical = str(csv_text or "")
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "versionId": "BOM-" + digest[:10].upper(),
        "kind": kind,
        "sha256": digest,
        "hash": digest[:16],
        "sourceHash": _items_source_hash(items),
        "parentVersionId": parent_version_id,
        "source": source,
        "recordId": record_id,
        "createdAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _entry_version_id(entry: Optional[Dict[str, Any]]) -> str:
    """当前会话工作版本 ID；用于把参数核对结果绑定到具体 BOM 版本。"""
    if not entry:
        return ""
    return str((entry.get("workingVersion") or {}).get("versionId") or "")


def _invalidate_entry_verification(entry: Optional[Dict[str, Any]]) -> None:
    """使当前会话关联的旧参数核对结果失效，同时不影响其他审计会话。

    v0.6.7 真机修复：只清理当前会话 lastVerificationId 指向的那一条结果及其
    scope 映射；不再遍历清除其他会话的结果。没有 lastVerificationId 时也要
    标记 verificationInvalidated，阻止 latest 回退把别的/旧的核对结果当成当前版本。
    """
    if not entry:
        return
    old_vid = str(entry.get("lastVerificationId") or "")
    if old_vid:
        with _LOCK:
            old_result = _VERIFY_RESULTS.get(old_vid)
            # 只删除确实属于当前审计会话的结果，避免误删其他会话仍引用的核对证据
            if old_result is None or _verification_belongs_to_session(old_result, entry) \
                    or str(old_result.get("sessionAuditId") or "") == str(entry.get("auditId") or ""):
                _VERIFY_RESULTS.pop(old_vid, None)
                for skey, sval in list(_VERIFY_LATEST.items()):
                    if sval == old_vid:
                        _VERIFY_LATEST.pop(skey, None)
    entry["lastVerificationId"] = ""
    entry["verificationInvalidated"] = True
    entry["parameterVerificationStale"] = True


def _verification_belongs_to_session(result: Optional[Dict[str, Any]],
                                     entry: Optional[Dict[str, Any]]) -> bool:
    """判断一条参数核对结果是否属于当前审计会话（任务 C/D）。

    隔离规则：
    - 没有活动会话（CLI 单次核对）时不限制；
    - 结果带 ``sessionAuditId`` 时必须与会话 auditId 相同；
    - 旧结果没有会话绑定字段时，只有当前会话确实把它记成 lastVerificationId 才算本会话结果。
    这样即使两个工程 BOM 完全相同（来源哈希一致），也不会互相复用核对证据。
    """
    if not isinstance(result, dict):
        return False
    if entry is None:
        return True
    bound = str(result.get("sessionAuditId") or "")
    if not bound:
        return str(entry.get("lastVerificationId") or "") == str(result.get("verificationId") or "")
    return bound == str(entry.get("auditId") or "")


def _latest_verification_for(entry: Optional[Dict[str, Any]], scope: str) -> Optional[Dict[str, Any]]:
    """取当前会话可自动复用的最近参数核对结果；已失效时不回退旧结果。"""
    with _LOCK:
        if entry is not None:
            vid = str(entry.get("lastVerificationId") or "")
            # 任务 C：当前会话没有自己的核对结果（或已失效）时必须返回空。
            # 旧实现会回退到 scope / 全局最近结果，导致工程 B 看到工程 A 的核对证据。
            if not vid or entry.get("verificationInvalidated"):
                return None
            result = _VERIFY_RESULTS.get(vid)
            if not isinstance(result, dict):
                return None
            # 任务 03/04：latest 只返回未被标 stale、仍绑定当前工作版本的结果
            if result.get("stale") is True or result.get("registeredAsCurrent") is False:
                return None
            if str(result.get("workingVersionId") or "") != str(entry.get("workingVersion", {}).get("versionId") or ""):
                return None
            return result if _verification_belongs_to_session(result, entry) else None
        vid = _VERIFY_LATEST.get(scope, "")
        return _VERIFY_RESULTS.get(vid) if vid else None


def _active_cpl_public(entry: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """返回可放入 JSON 响应的 activeCpl 摘要（不含原始文件字节）。"""
    ac = (entry or {}).get("activeCpl") if isinstance(entry, dict) else None
    if not isinstance(ac, dict):
        return {}
    return {k: v for k, v in ac.items() if k not in {"bytes", "_bytes"}}


def _clear_active_cpl_state(entry: Optional[Dict[str, Any]]) -> None:
    """更换/清除 CPL 时立即让旧活动 CPL 与旧预检/一致性结果失效。"""
    if not isinstance(entry, dict):
        return
    entry["activeCpl"] = None
    entry["preflightResult"] = None
    entry["consistencyResult"] = None


def _invalidate_active_cpl(entry: Optional[Dict[str, Any]], reason: str) -> None:
    """把当前会话的活动 CPL 通过状态标记为 stale（不删除文件本身，重检时重新验证）。"""
    if not isinstance(entry, dict):
        return
    ac = entry.get("activeCpl")
    if not isinstance(ac, dict):
        return
    ac["stale"] = True
    ac["staleReason"] = str(reason or "文件或工程状态已变化，请重新检查")
    ac["validationStatus"] = "STALE"
    ac["passed"] = False


def _active_cpl_for_entry(entry: Optional[Dict[str, Any]], snapshot: Optional[Dict[str, Any]] = None,
                          *, require_current: bool = True) -> Optional[Dict[str, Any]]:
    """取当前会话仍绑定同一工作版本+同一 PCB 快照+同一工程的有效 activeCpl；失效则返回 None。"""
    if not isinstance(entry, dict):
        return None
    ac = entry.get("activeCpl")
    if not isinstance(ac, dict):
        return None
    if ac.get("stale") is True:
        return None
    if str(ac.get("workingBomVersionId") or "") != _entry_version_id(entry):
        _invalidate_active_cpl(entry, "BOM 工作版本已变化，请重新验证贴片坐标")
        return None
    snap = snapshot if isinstance(snapshot, dict) and snapshot else (entry.get("projectSnapshot") or {})
    snap = normalize_snapshot(snap) if isinstance(snap, dict) and snap.get("boards") is not None else {}
    snap_digest = str(snap.get("digest") or "")
    if require_current and snap_digest and str(ac.get("pcbGeometryHash") or "") != snap_digest:
        _invalidate_active_cpl(entry, "PCB 工程快照已变化，请重新验证贴片坐标")
        return None
    return ac


def _store_active_cpl(entry: Dict[str, Any], *, data: bytes, name: str,
                      parsed_cpl: Any, snapshot: Optional[Dict[str, Any]],
                      result_json: Optional[Dict[str, Any]] = None,
                      snapshot_validation: Optional[Dict[str, Any]] = None,
                      preserve_results: Optional[set] = None) -> Dict[str, Any]:
    """把一次 /api/cpl-check 或预检中的 CPL 验证结果存为当前会话唯一活动 CPL。

    P0-03/T06：更换活动 CPL 时，与旧 CPL 绑定的预检/一致性缓存必须立即失效；
    仅当调用方刚算出并写入对应结果时，才通过 preserve_results 保留该结果本身。
    """
    snap = normalize_snapshot(snapshot) if isinstance(snapshot, dict) and snapshot.get("boards") is not None else {}
    sv = snapshot_validation if isinstance(snapshot_validation, dict) else {}
    boards = [b for b in (snap.get("boards") or [])
              if isinstance(b, dict) and isinstance(b.get("pcb"), dict) and (b["pcb"].get("components") or [])]
    board_id = pcb_uuid = ""
    if len(boards) == 1:
        board_id = str(boards[0].get("boardId") or "")
        pcb_uuid = str((boards[0].get("pcb") or {}).get("uuid") or "")
    items = list(entry.get("items") or [])
    from .cpl import classify_bom_item
    non_smt_refs = sorted({
        str(ref).upper() for it in items
        for ref in (getattr(it, "designators", None) or [])
        if classify_bom_item(it) != "smt"
    })
    assembly_policy_hash = hashlib.sha256(json.dumps({
        "nonSmtRefs": non_smt_refs,
        "items": _items_content_hash(items),
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    ac = {
        "fileName": str(name or "cpl.csv"),
        "sourceHash": hashlib.sha256(data).hexdigest()[:16],
        "cplSourceHash": hashlib.sha256(data).hexdigest()[:16],
        "bytes": bytes(data),
        "rows": len(getattr(parsed_cpl, "rows", []) or []),
        "xUnit": str(getattr(parsed_cpl, "x_unit", "") or ""),
        "yUnit": str(getattr(parsed_cpl, "y_unit", "") or ""),
        "projectId": str(snap.get("projectId") or (entry.get("projectSnapshot") or {}).get("projectId") or ""),
        "auditId": str(entry.get("auditId") or ""),
        "boardId": board_id,
        "pcbUuid": pcb_uuid,
        "workingBomVersionId": _entry_version_id(entry),
        "workingVersionId": _entry_version_id(entry),
        "pcbGeometryHash": str(snap.get("digest") or ""),
        "snapshotDigest": str(snap.get("digest") or ""),
        "assemblyPolicyHash": assembly_policy_hash,
        "validationStatus": str(sv.get("status") or "UNVERIFIED").upper(),
        "checked": bool(sv.get("checked")),
        "compared": int(sv.get("compared") or 0),
        "matched": int(sv.get("matched") or 0),
        "mismatched": int(sv.get("mismatched") or 0),
        "unverifiedCount": int(sv.get("unverifiedCount") or 0),
        "reason": str(sv.get("reason") or ""),
        "issues": list(sv.get("issues") or [])[:20],
        "bomCplOk": bool((result_json or {}).get("ok", True)),
        "bomCplCounts": dict((result_json or {}).get("counts") or {}),
        "stale": False,
        "staleReason": "",
        "validatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    entry["activeCpl"] = ac
    # 旧 CPL 关联的缓存结果不能继续被 latest API/打包入口复用
    preserved = preserve_results or set()
    if "preflightResult" not in preserved:
        entry["preflightResult"] = None
    if "consistencyResult" not in preserved:
        entry["consistencyResult"] = None
    return ac


def _parse_request_cpl(req: Dict[str, Any]) -> Tuple[Optional[Any], bytes, str]:
    """解析请求里显式携带的 CPL（base64 或文本）；没有则返回 (None, b'', '')。"""
    from .cpl import parse_cpl

    cpl_name = str(req.get("cplName") or "cpl.csv")
    cpl_b64 = req.get("cplFileBase64") or req.get("cplBase64")
    if isinstance(cpl_b64, str) and cpl_b64:
        try:
            data = base64.b64decode(cpl_b64)
        except Exception as exc:
            raise ValueError(f"CPL 坐标文件解码失败：{exc}") from exc
        if not data:
            raise ValueError("坐标文件内容为空")
        return parse_cpl_bytes(data, cpl_name), data, cpl_name
    if isinstance(req.get("cplText"), str) and req["cplText"].strip():
        data = req["cplText"].encode("utf-8")
        suffix = Path(cpl_name).suffix.lower()
        if suffix not in _ALLOWED_SUFFIX:
            suffix = ".csv"
        with tempfile.TemporaryDirectory(prefix="easybom-req-cpl-") as tmp:
            cpl_path = Path(tmp) / ("cpl" + suffix)
            cpl_path.write_bytes(data)
            return parse_cpl(cpl_path, source_name=cpl_name), data, cpl_name
    return None, b"", ""


def _set_working_version(entry: Dict[str, Any], items: Any, csv_text: str, kind: str, *,
                         source: str = "", record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """切换当前工作版本，同时保留原始版本并使旧衍生结果失效。"""
    previous = entry.get("workingVersion") or {}
    meta = _make_version_meta(
        items, csv_text, kind,
        parent_version_id=str(previous.get("versionId") or ""),
        source=source,
        record_id=str((record or {}).get("transaction_id") or ""),
    )
    entry["items"] = list(items)
    entry["workingItems"] = list(items)
    entry["text"] = csv_text
    entry["workingVersion"] = meta
    entry.setdefault("versionHistory", []).append(meta)
    # 修复/撤销后旧问题、参数核对、供应链、一致性、预检结果全部失效
    entry["issuesStale"] = True
    entry["consistencyResult"] = None
    entry["preflightResult"] = None
    if isinstance(entry.get("supply"), dict) and entry["supply"]:
        supply = dict(entry["supply"])
        supply["stale"] = True
        entry["supply"] = supply
    entry["stale"] = bool(entry.get("stale"))
    # 使当前会话关联的旧参数核对结果不可再通过 latest / 预检 / 交付包取回。
    # 绑定工作版本 ID 并清理 lastVerificationId，避免“数量写法修复后来源哈希不变”时被复用。
    _invalidate_entry_verification(entry)
    # P0-03：工作 BOM 版本变化后，基于旧 BOM 装配范围/排除位号得到的 CPL 通过状态立即失效
    _invalidate_active_cpl(entry, "BOM 工作版本已变化（自动修复/撤销/重新导入），请重新上传并验证 CPL 坐标")
    return meta


def _verify_matches_current(verify_result: Optional[Dict[str, Any]], items: Any, text: str = "",
                            working_version_id: str = "", *,
                            entry: Optional[Dict[str, Any]] = None,
                            require_version_binding: bool = False) -> bool:
    """判断参数核对结果是否仍对应当前 BOM。

    除了来源哈希，还会核对绑定的工作版本 ID：有些修复只改数量文本写法，
    legacy 来源哈希可能不变，此时必须靠版本 ID 识别结果已过期。

    v0.6.7 最终收尾（任务 C/D）：
    - 传入 ``entry`` 时会检查结果是否属于该审计会话，避免跨工程复用；
    - ``require_version_binding=True``（存在活动会话的生产链路）要求结果必须绑定
      当前工作版本，无法确认版本关联的历史结果不再作为当前有效证据。
    """
    if not isinstance(verify_result, dict):
        return False
    # 任务 03：被登记流程明确标为 stale / 未登记为当前有效结果的，不得再作为当前证据
    if verify_result.get("stale") is True or verify_result.get("registeredAsCurrent") is False:
        return False
    if entry is not None and not _verification_belongs_to_session(verify_result, entry):
        return False
    bound_version = str(verify_result.get("workingVersionId") or "")
    if working_version_id:
        if bound_version != working_version_id:
            return False
    elif require_version_binding and not bound_version:
        return False
    source_hash = str(verify_result.get("sourceBomHash") or "").strip()
    if not source_hash:
        return False
    if source_hash == _items_source_hash(items):
        return True
    if text and source_hash == _text_bom_hash(text):
        # 任务 04：文本哈希命中还不够，文本解析后的有效 BOM 内容必须与 items 一致，
        # 防止只改数量写法（raw 来源哈希相同）的旧文本借哈希通过
        try:
            parsed = _parse_items_from_text(text, "BOM.csv")
        except Exception:
            return False
        return _items_content_hash(parsed) == _items_content_hash(items)
    return False


def _effective_change_record(entry: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """当前工作版本应随交付包展示的变更记录。

    v0.6.7 复核修复：修复后再撤销时，不能继续把旧“已应用”记录塞进交付包；
    apply_fix 写入 applied 记录，fix_undo 写入对应的 undone/reverted 记录，
    recheck 导入新 BOM 后清空。
    """
    if entry is None:
        return None
    if "effectiveChangeRecord" in entry:
        rec = entry.get("effectiveChangeRecord")
        return rec if isinstance(rec, dict) else None
    rec = (entry.get("lastFix") or {}).get("record") if isinstance(entry.get("lastFix"), dict) else None
    return rec if isinstance(rec, dict) else None


def _waiver_context_for_entry(entry: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从会话提取豁免作用域校验所需上下文（工程/审计批次/适用范围）。"""
    if not isinstance(entry, dict):
        return {}
    snap = entry.get("projectSnapshot") or entry.get("auditedSnapshot") or {}
    ctx = entry.get("context") or {}
    out: Dict[str, Any] = {}
    project_id = (snap.get("projectId") if isinstance(snap, dict) else "") \
        or ctx.get("projectId") or ctx.get("project_id") or ""
    audit_id = entry.get("auditId") or ctx.get("auditId") or ctx.get("audit_id") or ""
    scope = (snap.get("scope") if isinstance(snap, dict) else "") or ctx.get("scope") or ""
    # 快照可能把范围字段放在 meta/sourceMeta/source_meta 中，与 preflight_bom 的读取口径保持一致
    if isinstance(snap, dict):
        for meta_key in ("meta", "sourceMeta", "source_meta"):
            meta_obj = snap.get(meta_key)
            if not isinstance(meta_obj, dict):
                continue
            if not project_id:
                project_id = meta_obj.get("projectId") or meta_obj.get("project_id") or ""
            if not audit_id:
                audit_id = meta_obj.get("auditId") or meta_obj.get("audit_id") or ""
            if not scope:
                scope = meta_obj.get("scope") or ""
    if str(project_id or "").strip():
        out["projectId"] = str(project_id).strip()
    if str(audit_id or "").strip():
        out["auditId"] = str(audit_id).strip()
    if str(scope or "").strip():
        out["scope"] = str(scope).strip()
    return out


def _issue_payloads_from_entry(entry: Dict[str, Any]) -> List[Dict[str, Any]]:
    payload = entry.get("payload") or {}
    issues = payload.get("issues")
    if isinstance(issues, list):
        return issues
    return [_issue_payload(i) for i in entry.get("issues") or []]


def _sync_snapshot_for_entry(entry: Dict[str, Any], raw_snapshot: Any,
                             *, source: str = "eda_page") -> Dict[str, Any]:
    """把页面/CLI 采集的工程快照同步到当前审计会话，并比较是否发生工程修改。"""
    snapshot = normalize_snapshot(raw_snapshot, source=source)
    old_snapshot = entry.get("projectSnapshot") if isinstance(entry.get("projectSnapshot"), dict) else {}
    if old_snapshot and old_snapshot.get("digest") and old_snapshot.get("digest") != snapshot.get("digest"):
        # P0-03：PCB 快照/坐标基准变化后，旧 CPL 通过状态立即失效，必须重新验证
        _invalidate_active_cpl(entry, "PCB 工程快照/布局已变化，请重新验证贴片坐标")
    items = list(entry.get("items") or [])
    latest_index = build_instance_index(items, snapshot)
    audited_snapshot = entry.get("auditedSnapshot") or entry.get("projectSnapshot") or {}
    audited_index = entry.get("auditedIndex") or entry.get("instanceIndex")
    baseline = _snapshot_component_count(audited_snapshot) == 0
    if baseline:
        # 审计时只有工程名字/图页名字（没有器件级快照）：第一次采集作为基线，不判过期
        report = detect_changes(None, latest_index)
        report["changed"] = False
        report["baseline"] = True
        entry["auditedSnapshot"] = snapshot
        entry["auditedIndex"] = latest_index
        entry["stale"] = False
    else:
        report = detect_changes(audited_index, latest_index)
        report["baseline"] = False
        # 保留本次审计基线，后续同步只更新 latest snapshot/index，不能覆盖 audited*
        if not entry.get("auditedSnapshot"):
            entry["auditedSnapshot"] = audited_snapshot
        if not entry.get("auditedIndex"):
            entry["auditedIndex"] = audited_index
        # 快照有变化先整体标记 Stale；BOM 是否可仅凭旧 BOM 重核解除由 recheck 按 affectsBom 判定
        entry["stale"] = bool(entry.get("stale")) or bool(report.get("changed"))
    entry["projectSnapshot"] = snapshot
    entry["instanceIndex"] = latest_index
    entry["changeReport"] = report
    previous_payloads = entry.get("previousIssues") or []
    current_payloads = _issue_payloads_from_entry(entry)
    # v0.6.2：首次采集仅是建立基线，不应把全部当前问题误标为「已变化」。
    status_report = report
    if report.get("baseline"):
        status_report = {**report, "affectedDesignators": [], "removedDesignators": []}
    entry["issueStatuses"] = compute_issue_statuses(
        previous_payloads, current_payloads, change_report=status_report,
        waived=entry.get("waivedIssues"), stale=bool(entry.get("stale")),
        waiver_context=_waiver_context_for_entry(entry),
    )
    entry["payload"]["project"] = _project_payload(entry)
    return report


def sync_project_snapshot(req: Dict[str, Any]) -> Dict[str, Any]:
    """POST /api/project/snapshot：接收工程快照，比较变化并标记旧结果 Stale。"""
    entry = _active_session_or_error()
    raw = req.get("snapshot")
    if raw is None and isinstance(req.get("snapshotBase64"), str):
        try:
            raw = json.loads(base64.b64decode(req["snapshotBase64"]).decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"工程快照解码失败：{exc}") from exc
    if raw is None:
        raise ValueError("缺少工程快照 snapshot")
    with _LOCK:
        report = _sync_snapshot_for_entry(entry, raw, source=str(req.get("source") or "eda_page"))
        state = get_project_state()
    return {
        "ok": True,
        "auditId": entry.get("auditId", ""),
        "project": state["project"],
        "changeReport": report,
        "changeSummary": summarize_changes_for_ui(report),
        "stale": bool(entry.get("stale")),
        "instanceSummary": (entry.get("instanceIndex") or {}).get("summary") or {},
        "issueStatuses": entry.get("issueStatuses") or {},
        "activeCpl": _active_cpl_public(entry),
        "cplInvalidated": bool((entry.get("activeCpl") or {}).get("stale")) if isinstance(entry.get("activeCpl"), dict) else False,
    }


def get_project_state() -> Dict[str, Any]:
    """当前会话的工程上下文：实例索引摘要 + 变化报告 + 问题状态。"""
    with _LOCK:
        entry = _active_entry() or {}
        project = _project_payload(entry)
        return {
            "auditId": entry.get("auditId", ""),
            "project": project,
            "changeReport": entry.get("changeReport") or {},
            "changeSummary": project.get("changeSummary") or "",
            "stale": bool(entry.get("stale")),
            "issueStatuses": entry.get("issueStatuses") or {},
            "index": index_projection(entry.get("instanceIndex")),
        }


def _parse_items_from_text(text: str, name: str = "BOM.csv") -> List[BomItem]:
    payload = str(text or "")
    if not payload.strip():
        raise ValueError("bomText 为空")
    suffix = Path(name or "BOM.csv").suffix.lower()
    if suffix not in _ALLOWED_SUFFIX:
        suffix = ".csv"
    with tempfile.TemporaryDirectory(prefix="easybom-recheck-") as tmp:
        path = Path(tmp) / ("upload" + suffix)
        path.write_text(payload, encoding="utf-8")
        items = load_bom(path)
        for item in items:
            item.source_file = name or "BOM.csv"
        return items


def _false_like_flag(value: Any) -> bool:
    """判断快照 addIntoBom 是否明确为“不进 BOM”。"""
    if isinstance(value, bool):
        return value is False
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, str):
        return value.strip().lower() in {
            "false", "0", "no", "n", "off", "否", "不贴", "不进bom", "exclude", "excluded",
        }
    return False


def _bom_snapshot_mismatches(items: List[BomItem], snapshot: Any) -> List[str]:
    """核对提交的新 BOM 是否确实对应最新工程快照。

    v0.6.7 复核修复：recheck 不能因为请求里带了任意非空 bomText 就解除 stale；
    只有 BOM 的位号、器件值、封装/料号等字段能与最新快照逐项对上，才允许清除过期状态。
    无法证明一致（缺快照/缺位号/值或料号不同）时返回差异，调用方继续保持 stale。
    """
    if not isinstance(snapshot, dict) or not (snapshot.get("boards") or []):
        return ["缺少最新工程快照，无法验证提交的 BOM 是否对应最新工程"]
    try:
        index = build_instance_index(items, snapshot)
    except Exception as exc:  # 快照结构异常时同样不能放行
        return [f"最新工程快照解析失败：{exc}"]
    instances = list(index.get("instances") or [])
    snap_instances = [x for x in instances
                      if x.get("schematicCandidates") or x.get("pcbCandidates")]
    if not snap_instances:
        return ["最新工程快照没有可用于核对的器件，无法验证提交的 BOM 是否最新"]
    problems: List[str] = []
    for inst in snap_instances:
        ref = str(inst.get("designator") or "")
        sch_cands = list(inst.get("schematicCandidates") or [])
        pcb_cands = list(inst.get("pcbCandidates") or [])
        flags = [c.get("addIntoBom") for c in (sch_cands + pcb_cands)
                 if c.get("addIntoBom") is not None]
        if flags and all(_false_like_flag(f) for f in flags):
            continue  # 快照明确声明不进 BOM 的器件不要求出现在 BOM
        # v0.6.7 二次复核修复：没有 addIntoBom 标记的 PCB-only 器件不能默认视为“不进 BOM”；
        # 除非快照明确标记不进 BOM，否则缺失位号必须判为不匹配。
        bom = inst.get("bom")
        if not bom:
            problems.append(f"位号 {ref} 在最新工程快照中存在，但提交的 BOM 缺少该位号")
            continue
        snap_values = [str(c.get("value") or "").strip() for c in sch_cands
                       if str(c.get("value") or "").strip()]
        bom_value = str(bom.get("value") or "").strip()
        if snap_values:
            snap_value = snap_values[0]
            if not bom_value:
                problems.append(f"位号 {ref} 在提交的 BOM 中缺少值（快照为 {snap_value}）")
            elif not values_equivalent(
                snap_value, bom_value,
                category=str(bom.get("category") or ""), designator=ref,
            ):
                problems.append(
                    f"位号 {ref} 的值与最新快照不一致：快照 {snap_value} / BOM {bom_value}"
                )
        snap_fps = [str(c.get("footprint") or "").strip()
                    for c in (sch_cands + pcb_cands) if str(c.get("footprint") or "").strip()]
        bom_fp = str(bom.get("footprint") or "").strip()
        # v0.6.7 二次复核修复：快照有封装而 BOM 封装为空时也必须报差异，
        # 不能因为 bom_fp 为空就跳过封装一致性校验。
        if snap_fps:
            if not bom_fp:
                problems.append(f"位号 {ref} 在提交的 BOM 中缺少封装（快照为 {snap_fps[0]}）")
            elif not _packages_compatible(snap_fps[0], bom_fp):
                problems.append(
                    f"位号 {ref} 的封装与最新快照不一致：快照 {snap_fps[0]} / BOM {bom_fp}"
                )
        for field, label in (("mpn", "制造商料号"), ("supplier_pn", "供应商料号"),
                             ("manufacturer", "制造商")):
            snap_val = next((str(c.get(field) or "").strip()
                             for c in (sch_cands + pcb_cands)
                             if str(c.get(field) or "").strip()), "")
            bom_val = str(bom.get(field) or "").strip()
            if snap_val and not bom_val:
                problems.append(f"位号 {ref} 在提交的 BOM 中缺少{label}（快照为 {snap_val}）")
            elif snap_val and bom_val and snap_val.upper() != bom_val.upper():
                problems.append(
                    f"位号 {ref} 的{label}与最新快照不一致：快照 {snap_val} / BOM {bom_val}"
                )
    snap_refs = {str(x.get("designator") or "") for x in snap_instances}
    extra_refs = sorted({
        str(x.get("designator") or "") for x in instances
        if x.get("bom") and str(x.get("designator") or "") not in snap_refs
    })
    if extra_refs:
        problems.append("提交的 BOM 包含最新工程快照中不存在的位号：" + "、".join(extra_refs))
    return problems


def recheck_project(req: Dict[str, Any]) -> Dict[str, Any]:
    """POST /api/project/recheck：按受影响位号增量复审，或全量重新审计。

    增量结果会与全量离线审计做一致性对照；不一致时自动回退全量结果。
    供应链在线模式或显式 ``mode=full`` 时直接走全量重审（复用缓存，不重复造逻辑）。
    """
    entry = _active_session_or_error()
    with _LOCK:
        snapshot_raw = req.get("snapshot")
        if snapshot_raw is not None:
            _sync_snapshot_for_entry(entry, snapshot_raw,
                                     source=str(req.get("source") or "eda_page"))
        new_items = None
        if isinstance(req.get("bomText"), str) and req["bomText"].strip():
            new_items = _parse_items_from_text(req["bomText"], str(req.get("bomName") or entry.get("name") or "BOM.csv"))
        items = new_items if new_items is not None else list(entry.get("items") or [])
        if not items:
            raise ValueError("当前会话没有物料，请先审计 BOM")

        # v0.6.7：快照已发生影响 BOM 的变化时，旧 BOM 不得借新快照“洗白”；
        # 第二次复核修复：即使请求带了 bomText，也必须验证它与最新快照的位号/值/封装/料号一致。
        current_report = entry.get("changeReport") or {}
        affects_bom = bool(current_report.get("affectsBom") or current_report.get("bomAffecting"))
        latest_snapshot = entry.get("projectSnapshot") or {"projectName": entry.get("name") or "", "boards": []}
        if affects_bom and (bool(entry.get("stale")) or bool(current_report.get("changed"))):
            block_message = ""
            bom_mismatches: List[str] = []
            if new_items is None:
                block_message = "工程快照发生影响 BOM 的变更，当前 BOM 已过期；请重新读取或上传最新 BOM 后再核对。"
            else:
                bom_mismatches = _bom_snapshot_mismatches(new_items, latest_snapshot)
                if bom_mismatches:
                    block_message = (
                        "提交的 BOM 与最新工程快照不一致，仍按过期处理；请重新读取或上传最新 BOM 后再核对。"
                    )
            if block_message:
                entry["stale"] = True
                payload = dict(entry.get("payload") or {})
                old_issues = list(payload.get("issues") or [])
                payload["project"] = _project_payload(entry)
                payload["issueStatuses"] = entry.get("issueStatuses") or {}
                payload["stale"] = True
                payload["requiresFreshBom"] = True
                entry["payload"] = payload
                payload["recheck"] = {
                    "mode": "stale_blocked",
                    "affectedDesignators": list(current_report.get("affectedDesignators") or []),
                    "changeReport": current_report,
                    "changeSummary": summarize_changes_for_ui(current_report),
                    "stale": True,
                    "requiresFreshBom": True,
                    "bomMismatches": bom_mismatches,
                    "message": block_message,
                    "issueCount": len(old_issues),
                    "errorCount": sum(1 for i in old_issues if i.get("level") == "Error"),
                    "warningCount": sum(1 for i in old_issues if i.get("level") == "Warning"),
                    "infoCount": sum(1 for i in old_issues if i.get("level") == "Info"),
                }
                return payload

        # 如果只收到新 BOM 文本（没有新快照），用当前快照重建实例索引并比较差异
        latest_index = build_instance_index(items, latest_snapshot)
        audited_index = entry.get("auditedIndex") or entry.get("instanceIndex")
        change_report = entry.get("changeReport") or {}
        if new_items is not None:
            change_report = detect_changes(audited_index, latest_index)
            entry["instanceIndex"] = latest_index
            entry["changeReport"] = change_report
            entry["stale"] = bool(change_report.get("changed")) or bool(entry.get("stale"))

        requested_refs = req.get("designators")
        if isinstance(requested_refs, list) and requested_refs:
            changed_refs = [str(x).strip().upper() for x in requested_refs if str(x).strip()]
        else:
            changed_refs = list(change_report.get("affectedDesignators") or [])
            # 如果没有任何快照变化但用户点“重新核对相关器件”，默认全量更安全
        mode = str(req.get("mode") or ("affected" if changed_refs else "full")).lower()
        if req.get("full") is True:
            mode = "full"
        if entry.get("lcsc"):
            mode = "full"
        if mode == "affected" and not changed_refs:
            mode = "full"

        previous_issues = list(entry.get("issues") or [])
        previous_payloads = _issue_payloads_from_entry(entry)
        recheck_meta: Dict[str, Any] = {"mode": mode, "affectedDesignators": changed_refs}
        if mode == "affected":
            full_issues = _filter_issues(audit_items(items, rule_pack=entry.get("rule_pack", "")))
            result = quick_recheck(
                items, previous_issues, changed_refs,
                rule_pack=entry.get("rule_pack", ""), provider=None,
                full_issues=full_issues, verify_full=False,
            )
            issues = _filter_issues(result["issues"])
            recheck_meta.update({
                "affectedRows": result.get("affectedRows") or [],
                "globalRules": result.get("globalRules") or [],
                "consistentWithFull": result.get("consistentWithFull", True),
                "fallbackFull": result.get("fallbackFull", False),
                "keptCount": result.get("keptCount", 0),
                "recomputedLocalCount": result.get("recomputedLocalCount", 0),
                "recomputedGlobalCount": result.get("recomputedGlobalCount", 0),
                "newIssueCount": result.get("newIssueCount", 0),
                "resolvedIssueCount": result.get("resolvedIssueCount", 0),
            })
        else:
            raw_issues, supply = _audit_with_supply(items, bool(entry.get("lcsc")), entry.get("rule_pack", ""))
            issues = _filter_issues(raw_issues)
            entry["supply"] = supply
            recheck_meta.update({
                "affectedRows": [], "globalRules": [], "consistentWithFull": True,
                "fallbackFull": False, "newIssueCount": None, "resolvedIssueCount": None,
            })

        payload = build_payload(
            items, issues, entry.get("name") or "当前工程", ai_adapter.MODE_OFFLINE,
            supply=entry.get("supply") or {}, rule_pack=entry.get("rule_pack") or "",
            context=entry.get("context") or {},
        )
        payload["auditId"] = entry.get("auditId", "")
        if isinstance(payload.get("fix"), dict):
            payload["fix"]["auditId"] = entry.get("auditId", "")

        issue_statuses = compute_issue_statuses(
            previous_payloads, payload.get("issues") or [],
            change_report=change_report, waived=entry.get("waivedIssues"), stale=False,
            waiver_context=_waiver_context_for_entry(entry),
        )
        entry.update({
            "items": items,
            "workingItems": list(items),
            "issues": issues,
            "payload": payload,
            "text": str(req.get("bomText")) if new_items is not None else entry.get("text", ""),
            "previousIssues": previous_payloads,
            "issueStatuses": issue_statuses,
            "auditedSnapshot": latest_snapshot,
            "auditedIndex": latest_index,
            "instanceIndex": latest_index,
            "changeReport": change_report,
            "lastChangeReport": change_report,
            "stale": False,
            "issuesStale": False,
            "consistencyResult": None,
            "preflightResult": None,
        })
        if new_items is not None:
            prev_meta = entry.get("workingVersion") or {}
            new_meta = _make_version_meta(
                items, str(req.get("bomText") or ""), "recheck",
                parent_version_id=str(prev_meta.get("versionId") or ""),
                source=str(req.get("bomName") or entry.get("name") or ""),
            )
            entry["workingVersion"] = new_meta
            entry.setdefault("versionHistory", []).append(new_meta)
            # 重新核对导入新 BOM 也属于工作版本变化，旧参数核对不得继续复用
            _invalidate_entry_verification(entry)
            # 新 BOM 已刷新工作版本，旧修复/撤销记录不再代表当前版本
            entry["effectiveChangeRecord"] = None
        payload["project"] = _project_payload(entry)
        payload["issueStatuses"] = issue_statuses
        history = _HISTORY.setdefault(entry.get("name") or _session_key(entry.get("name", "")), [])
        if history:
            history[-1]["items"] = items
            history[-1]["issues"] = list(issues)
            history[-1]["text"] = entry.get("text", "")
        result_payload = dict(payload)
        result_payload["recheck"] = {
            **recheck_meta,
            "changeReport": change_report,
            "changeSummary": summarize_changes_for_ui(change_report),
            "stale": False,
            "issueCount": len(issues),
            "errorCount": sum(1 for i in issues if i.level == "Error"),
            "warningCount": sum(1 for i in issues if i.level == "Warning"),
            "infoCount": sum(1 for i in issues if i.level == "Info"),
        }
        result_payload["project"] = _project_payload(entry)
        result_payload["issueStatuses"] = issue_statuses
        return result_payload


def set_issue_status(req: Dict[str, Any]) -> Dict[str, Any]:
    """POST /api/issue-status：人工标记问题豁免/恢复，返回最新生命周期状态。"""
    entry = _active_session_or_error()
    finding = str(req.get("findingId") or "").strip()
    if not finding:
        raise ValueError("缺少 findingId")
    status = str(req.get("status") or "").strip().lower()
    with _LOCK:
        waived = dict(entry.get("waivedIssues") or {})
        if status in {"waived", "waive", "豁免"}:
            rec = {
                "note": str(req.get("note") or "人工标记豁免"),
                "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "manualMark": True,
            }
            approved_by = str(req.get("approvedBy") or req.get("approver") or "").strip()
            if approved_by:
                rec["approvedBy"] = approved_by
                rec["manualMark"] = False
            if req.get("expiresAt"):
                rec["expiresAt"] = str(req.get("expiresAt"))
            if req.get("scope"):
                rec["scope"] = str(req.get("scope"))
            ctx_snapshot = entry.get("projectSnapshot") or {}
            if ctx_snapshot.get("projectId") or (entry.get("context") or {}).get("projectId"):
                rec["projectId"] = str(ctx_snapshot.get("projectId") or (entry.get("context") or {}).get("projectId"))
            if entry.get("auditId"):
                rec["auditId"] = str(entry.get("auditId"))
            waived[finding] = rec
        else:
            waived.pop(finding, None)
        entry["waivedIssues"] = waived
        entry["issueStatuses"] = compute_issue_statuses(
            entry.get("previousIssues") or [], _issue_payloads_from_entry(entry),
            change_report=entry.get("changeReport"), waived=waived,
            stale=bool(entry.get("stale")),
            waiver_context=_waiver_context_for_entry(entry),
        )
        entry["payload"]["project"] = _project_payload(entry)
        entry["payload"]["issueStatuses"] = entry["issueStatuses"]
        return {
            "ok": True,
            "issueStatuses": entry["issueStatuses"],
            "project": _project_payload(entry),
        }


def run_consistency_check(req: Dict[str, Any]) -> Dict[str, Any]:
    """v0.6.3 POST /api/consistency：多源工程一致性联合检查。

    支持复用当前审计会话 BOM（或传 bomText）、工程快照/PCB 导出、CPL 文件、
    参数目录（或 useLatestVerify 复用当前标签页最近一次采购核对结果）。
    """
    from .verify import ParameterCatalog, verify_items

    # 任务 03：整次请求只取一次会话/版本/物料/快照依据，后续不得再分别取第二份可能已变化的状态
    basis_ctx = _verification_session_ctx()
    entry = basis_ctx["entry"]
    session_items = list(basis_ctx["items"])
    session_name = basis_ctx["name"] or "当前BOM.csv"
    scope = basis_ctx["scope"]
    working_version_id = basis_ctx["versionId"]
    session_snapshot = basis_ctx.get("snapshot")

    bom_text = str(req.get("bomText") or "").strip()
    bom_name = str(req.get("bomName") or req.get("name") or session_name)
    if bom_text:
        items = _parse_items_from_text(bom_text, bom_name)
    else:
        items = session_items
    if not items:
        raise ValueError("还没有审计结果，请先审计 BOM，或提供 bomText")

    snapshot = req.get("snapshot") if isinstance(req.get("snapshot"), dict) else None
    # 请求未带工程快照时，复用当前审计会话已同步的工程快照（若存在）
    if snapshot is None and isinstance(session_snapshot, dict) and session_snapshot.get("boards"):
        snapshot = session_snapshot
    pcb_export = None
    pcb_b64 = req.get("pcbFileBase64") or req.get("pcbBase64")
    if isinstance(pcb_b64, str) and pcb_b64:
        try:
            pcb_data = base64.b64decode(pcb_b64)
        except Exception as exc:
            raise ValueError(f"PCB 元件清单文件解码失败：{exc}") from exc
        pcb_export = parse_pcb_export_bytes(pcb_data, str(req.get("pcbName") or "pcb.csv"))
    elif isinstance(req.get("pcbRows"), list):
        pcb_export = {"name": str(req.get("pcbName") or "PCB 导出"),
                      "source": "pcb_export", "components": list(req["pcbRows"])}

    # P0-03：显式请求 CPL 优先；未携带时复用当前会话唯一 activeCpl（绑定当前 BOM/快照才有效）
    parsed_cpl, req_cpl_bytes, cpl_name = _parse_request_cpl(req)
    cpl_bytes_used, cpl_name_used = req_cpl_bytes, cpl_name
    if parsed_cpl is None:
        ac = _active_cpl_for_entry(entry, snapshot)
        if ac and isinstance(ac.get("bytes"), (bytes, bytearray)):
            try:
                parsed_cpl = parse_cpl_bytes(bytes(ac["bytes"]), str(ac.get("fileName") or "cpl.csv"))
                cpl_bytes_used = bytes(ac["bytes"])
                cpl_name_used = str(ac.get("fileName") or "cpl.csv")
            except Exception:
                parsed_cpl = None
                _invalidate_active_cpl(entry, "活动 CPL 解析缓存失效，请重新上传/检查")

    verify_result: Optional[Dict[str, Any]] = None
    # 请求内现场计算的结果天然对应当前 items；只有从存储复用的结果才需要判定是否过期
    verify_fresh = False
    verification_stale_ignored = False
    verification_id_req = str(req.get("verificationId") or "").strip()
    if verification_id_req:
        with _LOCK:
            verify_result = _VERIFY_RESULTS.get(verification_id_req)
        if verify_result is None:
            raise ValueError(f"找不到参数核对结果：{verification_id_req}")
    elif _truthy(req.get("useLatestVerify")):
        # 按当前审计会话取最近一次参数核对，避免跨工程/跨标签页串用；
        # 修复或撤销后 entry.verificationInvalidated=True 时不会回退旧结果。
        verify_result = _latest_verification_for(entry, scope)

    catalog_b64 = req.get("catalogFileBase64") or req.get("catalogBase64")
    if isinstance(catalog_b64, str) and catalog_b64:
        try:
            cat_data = base64.b64decode(catalog_b64)
        except Exception as exc:
            raise ValueError(f"参数目录文件解码失败：{exc}") from exc
        catalog = ParameterCatalog.from_bytes(cat_data, str(req.get("catalogName") or "catalog.json"))
        params = req.get("params")
        # 任务 03：与请求开头同一份 basis_ctx 固定会话/版本快照，不在计算前另取新的会话状态
        verify_ctx = basis_ctx
        verify_result = verify_items(items, catalog, params if isinstance(params, dict) else None, name=bom_name)
        verify_result["sourceBomHash"] = _text_bom_hash(bom_text) if bom_text else _items_source_hash(items)
        bind_verify = verify_ctx["entry"] is not None and (
            not bom_text or _text_matches_session(verify_ctx, bom_text, bom_name)
        )
        if bind_verify:
            verify_result["workingVersionId"] = verify_ctx.get("versionId", "")
        verify_result = _register_verification(verify_result, verify_ctx, bind_entry=bind_verify)
        # 任务 03：verify_fresh 只表示现场新算；登记时若发现计算期间版本/快照变化，
        # registeredAsCurrent=False 的结果不得当作当前会话有效证据
        if bind_verify and not verify_result.get("registeredAsCurrent"):
            verify_result = None
            verification_stale_ignored = True
        else:
            verification_stale_ignored = False
            verify_fresh = True
    elif isinstance(req.get("catalog"), (dict, list)):
        catalog = ParameterCatalog.from_obj(req["catalog"], name=str(req.get("catalogName") or "catalog"))
        verify_result = verify_items(items, catalog, req.get("params") if isinstance(req.get("params"), dict) else None, name=bom_name)
        verify_result["sourceBomHash"] = _text_bom_hash(bom_text) if bom_text else _items_source_hash(items)
        if not bom_text:
            verify_result["workingVersionId"] = working_version_id
        verify_fresh = True
    if verify_result is not None and not verify_fresh and not _verify_matches_current(
        verify_result, items, bom_text or str(basis_ctx.get("text") or ""),
        working_version_id=working_version_id,
        entry=entry,
        require_version_binding=entry is not None,
    ):
        verify_result = None

    result = check_consistency(
        items, snapshot, parsed_cpl, verify_result,
        source_meta=req.get("sourceMeta") if isinstance(req.get("sourceMeta"), dict) else req.get("source_meta"),
        profile=str(req.get("profile") or "strict"),
        variant=str(req.get("variant") or ""),
        revision=str(req.get("revision") or ""),
        bom_name=bom_name,
        pcb_export=pcb_export,
    )
    result["auditId"] = (entry or {}).get("auditId", "")
    result["verificationId"] = (verify_result or {}).get("verificationId", "")
    if verification_stale_ignored:
        result["verificationStaleIgnored"] = True
    with _LOCK:
        if entry is not None:
            # 任务 03：仅当会话/版本/快照仍与本次请求开始时一致，才写入 latest 一致性结果
            basis_ok, basis_reason = _basis_still_current(basis_ctx)
            if basis_ok:
                entry["consistencyResult"] = result
                if parsed_cpl is not None and cpl_bytes_used:
                    # 预检/一致性现场验证过的 CPL 同步登记为活动 CPL，旧通过结果已因绑定失效
                    _store_active_cpl(
                        entry, data=cpl_bytes_used, name=cpl_name_used or "cpl.csv",
                        parsed_cpl=parsed_cpl, snapshot=snapshot,
                        snapshot_validation=result.get("cplSnapshotValidation") or {},
                        preserve_results={"consistencyResult"},
                    )
            else:
                result["staleDuringCheck"] = True
                result["staleDuringCheckReason"] = basis_reason
    return result


def latest_consistency() -> Optional[Dict[str, Any]]:
    with _LOCK:
        entry = _active_entry()
        return dict((entry or {}).get("consistencyResult") or {}) or None


def run_preflight_check(req: Dict[str, Any]) -> Dict[str, Any]:
    """v0.6.4 POST /api/preflight：打样前一键检查。

    默认复用当前审计会话的 BOM、工程快照、供应链结果与最近一次参数核对；
    请求也可显式传入 bomText / snapshot / pcb / cpl / catalog，便于单项重跑。
    """
    from .verify import ParameterCatalog, verify_items

    with _LOCK:
        # 任务 03：整次预检只取一次会话/版本/物料/快照依据（含深拷贝物料），后续统一使用 basis_ctx
        basis_ctx = _verification_session_ctx()
        entry = basis_ctx["entry"]
        session_items = list(basis_ctx["items"])
        session_name = basis_ctx["name"] or "当前BOM.csv"
        scope = basis_ctx["scope"]
        session_snapshot = basis_ctx.get("snapshot")
        raw_session_supply = dict((entry or {}).get("supply") or {})
        session_supply = raw_session_supply if not raw_session_supply.get("stale") else {}
        rule_pack = (entry or {}).get("rule_pack") or ""
        session_waivers = dict((entry or {}).get("waivedIssues") or {}) if entry is not None else None
        session_fix_record = _effective_change_record(entry)
        session_version = dict(basis_ctx.get("versionMeta") or {})
        working_version_id = basis_ctx["versionId"]
        session_context = dict((entry or {}).get("context") or {}) if entry is not None else {}
        session_audit_id = str((entry or {}).get("auditId") or "") if entry is not None else ""
        session_stale = bool((entry or {}).get("stale")) if entry is not None else False
        session_change_report = dict((entry or {}).get("changeReport") or {}) if entry is not None else {}

    bom_text = str(req.get("bomText") or "").strip()
    bom_name = str(req.get("bomName") or req.get("name") or session_name)
    if bom_text:
        items = _parse_items_from_text(bom_text, bom_name)
    else:
        items = session_items
    if not items:
        raise ValueError("还没有审计结果，请先审计 BOM，或提供 bomText")

    snapshot = req.get("snapshot") if isinstance(req.get("snapshot"), dict) else None
    if snapshot is None and isinstance(session_snapshot, dict) and session_snapshot.get("boards"):
        snapshot = session_snapshot

    pcb_export = None
    pcb_b64 = req.get("pcbFileBase64") or req.get("pcbBase64")
    if isinstance(pcb_b64, str) and pcb_b64:
        try:
            pcb_data = base64.b64decode(pcb_b64)
        except Exception as exc:
            raise ValueError(f"PCB 元件清单文件解码失败：{exc}") from exc
        pcb_export = parse_pcb_export_bytes(pcb_data, str(req.get("pcbName") or "pcb.csv"))
    elif isinstance(req.get("pcbRows"), list):
        pcb_export = {"name": str(req.get("pcbName") or "PCB 导出"),
                      "source": "pcb_export", "components": list(req["pcbRows"])}

    # P0-03：预检请求 CPL 优先；否则复用当前会话唯一 activeCpl（必须绑定当前 BOM/快照）
    parsed_cpl, req_cpl_bytes, cpl_name = _parse_request_cpl(req)
    cpl_bytes_used, cpl_name_used = req_cpl_bytes, cpl_name
    cpl_source = "request" if parsed_cpl is not None else ""
    if parsed_cpl is None:
        ac = _active_cpl_for_entry(entry, snapshot)
        if ac and isinstance(ac.get("bytes"), (bytes, bytearray)):
            try:
                parsed_cpl = parse_cpl_bytes(bytes(ac["bytes"]), str(ac.get("fileName") or "cpl.csv"))
                cpl_bytes_used = bytes(ac["bytes"])
                cpl_name_used = str(ac.get("fileName") or "cpl.csv")
                cpl_source = "activeCpl"
            except Exception:
                parsed_cpl = None
                _invalidate_active_cpl(entry, "活动 CPL 解析缓存失效，请重新上传/检查")
    if parsed_cpl is None and isinstance(req.get("cplCleared"), bool) and req.get("cplCleared"):
        # 显式清空活动 CPL：仅清除本会话引用，不静默退回旧缓存
        if isinstance(entry, dict):
            entry["activeCpl"] = None
        cpl_source = "cleared"

    # 参数核对：优先使用本次请求携带的目录；否则按显式 verificationId 或当前标签页最近一次核对复用
    verify_result: Optional[Dict[str, Any]] = None
    # 请求内现场计算的结果天然对应当前 items；只有从存储复用的结果才需要判定是否过期
    verify_fresh = False
    tried_latest_verify = False
    verification_stale_ignored = False
    verification_id_req = str(req.get("verificationId") or "").strip()
    catalog_b64 = req.get("catalogFileBase64") or req.get("catalogBase64")
    if isinstance(catalog_b64, str) and catalog_b64:
        try:
            cat_data = base64.b64decode(catalog_b64)
        except Exception as exc:
            raise ValueError(f"参数目录文件解码失败：{exc}") from exc
        catalog = ParameterCatalog.from_bytes(cat_data, str(req.get("catalogName") or "catalog.json"))
        # 任务 03：与请求开头同一份 basis_ctx 固定会话/版本快照，不在计算前另取新的会话状态
        verify_ctx = basis_ctx
        verify_result = verify_items(items, catalog, req.get("params") if isinstance(req.get("params"), dict) else None, name=bom_name)
        verify_result["sourceBomHash"] = _text_bom_hash(bom_text) if bom_text else _items_source_hash(items)
        bind_verify = verify_ctx["entry"] is not None and (
            not bom_text or _text_matches_session(verify_ctx, bom_text, bom_name)
        )
        if bind_verify:
            verify_result["workingVersionId"] = verify_ctx.get("versionId", "")
        verify_result = _register_verification(verify_result, verify_ctx, bind_entry=bind_verify)
        # 任务 03：verify_fresh 仅表示现场新算；若登记结果显示计算期间版本/快照已变化，
        # 该结果不得作为当前有效证据进入预检采购结论
        if bind_verify and not verify_result.get("registeredAsCurrent"):
            verify_result = None
            verification_stale_ignored = True
            verify_fresh = False
        else:
            verification_stale_ignored = False
            verify_fresh = True
    elif verification_id_req:
        with _LOCK:
            verify_result = _VERIFY_RESULTS.get(verification_id_req)
        if verify_result is None:
            raise ValueError(f"找不到参数核对结果：{verification_id_req}")
    elif req.get("useLatestVerify", True) is not False:
        tried_latest_verify = True
        verify_result = _latest_verification_for(entry, scope)
    # v0.6.7：修复/撤销/新 BOM 后旧参数核对失效，来源哈希/工作版本不匹配一律不复用。
    # 任务 C/D：复用结果还必须属于当前审计会话，并绑定当前工作版本；无法确认版本关联的
    # 历史结果不作为生产交付证据（现场计算的结果不受此限）。
    if verify_result is not None and not verify_fresh and not _verify_matches_current(
        verify_result, items, bom_text or str(basis_ctx.get("text") or ""),
        working_version_id=working_version_id,
        entry=entry,
        require_version_binding=entry is not None,
    ):
        verify_result = None
        verification_stale_ignored = True
    elif (
        verify_result is None and tried_latest_verify and not verify_fresh
        and entry is not None and str(entry.get("lastVerificationId") or "").strip()
    ):
        # 会话指向的最近核对结果存在但已被判定失效（版本/来源哈希不匹配或未绑定当前会话）
        verification_stale_ignored = True
    elif not verification_stale_ignored:
        # 保留上方 catalogFileBase64 分支中“登记时发现版本变化”的 stale 标记
        verification_stale_ignored = False

    # 供应链结果：请求可显式传入，否则复用当前审计会话的查询结果（不主动联网）
    supply = req.get("supply") if isinstance(req.get("supply"), dict) else None
    if supply is None and session_supply.get("enabled"):
        supply = session_supply

    profile = str(req.get("profile") or "personal")
    # v0.6.6 企业批量生产资料：显式请求优先，其次复用会话最近修复记录与豁免记录
    approved = req.get("approved") if "approved" in req else req.get("approvedParts")
    if "changeRecord" in req:
        change_record = req.get("changeRecord") if isinstance(req.get("changeRecord"), dict) else None
    else:
        change_record = session_fix_record if isinstance(session_fix_record, dict) else None
    if "waivers" in req:
        waivers = req.get("waivers")
    else:
        waivers = session_waivers
    # v0.6.7 二次复核修复：预检入口也必须执行快照与 BOM 一致性校验。
    # 原来只要请求带了 bomText 就跳过 stale 判定，导致快照已变更后仍可用旧 BOM 进入预检/打包；
    # 现在携带 bomText 时用 _bom_snapshot_mismatches 与最新快照核对，不匹配仍按过期处理。
    affects_bom = bool(
        session_change_report.get("affectsBom") or session_change_report.get("bomAffecting")
    )
    stale_context = bool(
        affects_bom and (session_stale or session_change_report.get("changed"))
    )
    project_stale = False
    project_stale_reasons: List[str] = []
    if stale_context:
        if not bom_text:
            project_stale = True
        else:
            project_stale_reasons = _bom_snapshot_mismatches(items, snapshot)
            project_stale = bool(project_stale_reasons)
    entry_waiver_ctx = _waiver_context_for_entry(entry)
    waiver_ctx = {
        "projectId": str(
            req.get("projectId") or session_context.get("projectId")
            or entry_waiver_ctx.get("projectId") or ""
        ),
        "auditId": str(req.get("auditId") or session_audit_id or entry_waiver_ctx.get("auditId") or ""),
        "scope": str(
            req.get("scope") or session_context.get("scope")
            or entry_waiver_ctx.get("scope") or ""
        ),
    }
    delivery_task = str(req.get("deliveryTask") or req.get("delivery_task") or "").strip()
    assembly_scope = str(req.get("assemblyScope") or req.get("assembly_scope") or "").strip()
    manual_review_approved = parse_manual_review_approved(req)
    result = preflight_bom(
        items,
        snapshot=snapshot,
        cpl=parsed_cpl,
        verify_result=verify_result,
        pcb_export=pcb_export,
        source_meta=req.get("sourceMeta") if isinstance(req.get("sourceMeta"), dict) else req.get("source_meta"),
        profile=profile,
        variant=str(req.get("variant") or ""),
        revision=str(req.get("revision") or ""),
        bom_name=bom_name,
        supply=supply,
        boards=int(req.get("boards") or 1),
        rule_pack=rule_pack,
        approved=approved,
        change_record=change_record,
        waivers=waivers,
        waiver_context=waiver_ctx,
        project_stale=project_stale,
        delivery_task=delivery_task,
        assembly_scope=assembly_scope,
        manual_review_approved=manual_review_approved,
    )
    result["auditId"] = session_audit_id
    result["verificationId"] = (verify_result or {}).get("verificationId", "")
    if verification_stale_ignored:
        result["verificationStaleIgnored"] = True
    if session_version and not bom_text:
        result["bomVersion"] = dict(session_version)
    elif bom_text:
        result["bomVersion"] = _make_version_meta(items, bom_text, "request", source=bom_name)
    if project_stale:
        result["projectStale"] = True
        if project_stale_reasons:
            result["projectStaleReasons"] = list(project_stale_reasons)
            # 将不一致原因写进 project_state 检查项，保证预检 JSON/PDF 都能明确说明为何过期
            for chk in result.get("checklist") or []:
                if chk.get("key") == "project_state":
                    chk["message"] = (
                        "提交的 BOM 与最新工程快照不一致，仍按过期处理，不能作为完整通过结论："
                        + "；".join(project_stale_reasons[:5])
                    )
                    chk["details"] = {
                        "stale": True,
                        "bomMismatches": list(project_stale_reasons),
                    }
    with _LOCK:
        if entry is not None:
            # 任务 03：保存 latest 预检结果前，复核会话/工作版本/工程快照仍与开始检查时一致；
            # 且请求若携带 bomText，必须确认为当前工作版本，旧文本的预检不得覆盖当前 latest。
            basis_ok, basis_reason = _basis_still_current(basis_ctx)
            request_matches_session = (not bom_text) or _text_matches_session(basis_ctx, bom_text, bom_name)
            # 兼容旧流程：会话因工程快照发生“影响 BOM”的变更而 stale 时，显式提交与最新快照
            # 完全一致的新 BOM 文本可作为本次预检/打包依据（旧 BOM 仍会因 projectStale 被阻断；
            # 任务 04 的“修复后旧文本”场景 stale_context 不成立，不会走此分支）。
            request_matches_snapshot = (
                not request_matches_session
                and bool(bom_text)
                and stale_context
                and isinstance(snapshot, dict)
                and bool(snapshot.get("boards"))
                and not _bom_snapshot_mismatches(items, snapshot)
            )
            if basis_ok and (request_matches_session or request_matches_snapshot):
                entry["preflightResult"] = result
                if parsed_cpl is not None and cpl_bytes_used and cpl_source in {"request", "activeCpl"}:
                    _store_active_cpl(
                        entry, data=cpl_bytes_used, name=cpl_name_used or "cpl.csv",
                        parsed_cpl=parsed_cpl, snapshot=snapshot or entry.get("projectSnapshot") or {},
                        snapshot_validation=result.get("cplSnapshotValidation") or {},
                        preserve_results={"preflightResult"},
                    )
            else:
                result["staleDuringCheck"] = True
                result["staleDuringCheckReason"] = basis_reason or "请求携带的 BOM 文本不是当前工作版本"
    return result


def latest_preflight() -> Optional[Dict[str, Any]]:
    with _LOCK:
        entry = _active_entry()
        return dict((entry or {}).get("preflightResult") or {}) or None


def run_package_request(req: Dict[str, Any]) -> Tuple[bytes, Dict[str, Any], str]:
    """v0.6.5 POST /api/package：生成交付 ZIP（production 对外生产包 / internal 内部完整包）。

    先复用打样前一键检查生成最新状态与报告，再把各项原始材料交给 delivery.build_delivery_zip。
    """
    from .delivery import build_delivery_zip

    # 任务 03：打包全过程绑定同一份会话/版本/快照依据；预检后、读取状态、生成交付包前后都复核
    package_basis_ctx = _verification_session_ctx()
    result = run_preflight_check(req)
    if result.get("staleDuringCheck"):
        raise ValueError(
            "预检未绑定到当前会话工作版本（"
            + str(result.get("staleDuringCheckReason") or "会话或版本已变化")
            + "），不能生成交付包；请刷新或重新审计、预检后再打包"
        )
    basis_ok, basis_reason = _basis_still_current(package_basis_ctx)
    if not basis_ok:
        raise ValueError(
            "预检期间项目状态已变化（" + basis_reason + "），预检结果已过期，不能生成交付包；请重新预检后再打包"
        )
    # v0.6.7 二次复核修复：旧 BOM 经预检/打包入口绕过 stale 时不得生成交付包。
    # 必须在 build_delivery_zip 之前阻断，避免旧 BOM 进入任何交付流程。
    if result.get("projectStale"):
        reasons = list(result.get("projectStaleReasons") or [])
        detail = ("：" + "；".join(reasons[:3])) if reasons else ""
        raise ValueError(
            "工程快照存在影响 BOM 的变更，当前 BOM 已过期或与最新快照不一致，不能生成交付包；"
            "请先重新核对并使用最新 BOM" + detail
        )
    with _LOCK:
        basis_ok, basis_reason = _basis_still_current(package_basis_ctx)
        if not basis_ok:
            raise ValueError(
                "读取打包材料前项目状态已变化（" + basis_reason + "），已取消打包；请重新预检后再打包"
            )
        entry = _active_entry()
        session_items = list((entry or {}).get("items") or [])
        session_text = str((entry or {}).get("text") or "")
        session_original_text = str((entry or {}).get("originalText") or session_text)
        session_version = dict((entry or {}).get("workingVersion") or {}) if entry is not None else {}
        session_name = (entry or {}).get("name") or "当前BOM.csv"
        session_snapshot = (entry or {}).get("projectSnapshot")
        raw_session_supply = dict((entry or {}).get("supply") or {})
        session_supply = raw_session_supply if not raw_session_supply.get("stale") else {}
        rule_pack = (entry or {}).get("rule_pack") or ""
        session_fix_record = _effective_change_record(entry)

    bom_name = str(req.get("bomName") or req.get("name") or session_name)
    bom_text_req = str(req.get("bomText") or "").strip()
    if bom_text_req:
        items = _parse_items_from_text(bom_text_req, bom_name)
        # 显式请求携带的 BOM 视为本次交付的原始输入
        bom_text = bom_text_req
    else:
        items = session_items
        # 原始 BOM 永远保留：交付包的 BOM_原始 使用会话最初输入，BOM_修订/采购清单使用当前工作版本
        bom_text = session_original_text
    if not items:
        raise ValueError("还没有审计结果，请先审计 BOM，或提供 bomText")

    snapshot = req.get("snapshot") if isinstance(req.get("snapshot"), dict) else None
    if snapshot is None and isinstance(session_snapshot, dict) and session_snapshot.get("boards"):
        snapshot = session_snapshot

    pcb_export = None
    pcb_b64 = req.get("pcbFileBase64") or req.get("pcbBase64")
    if isinstance(pcb_b64, str) and pcb_b64:
        try:
            pcb_export = parse_pcb_export_bytes(base64.b64decode(pcb_b64), str(req.get("pcbName") or "pcb.csv"))
        except Exception as exc:
            raise ValueError(f"PCB 元件清单文件解码失败：{exc}") from exc
    elif isinstance(req.get("pcbRows"), list):
        pcb_export = {"name": str(req.get("pcbName") or "PCB 导出"),
                      "source": "pcb_export", "components": list(req["pcbRows"])}

    # P0-03：打包只用“本次请求明确携带的 CPL”或绑定当前 BOM/快照的 activeCpl，
# 不允许读取另一个输入框遗留的旧文件；两者都没有时 parsed_cpl=None，由统一资格规则阻断。
    parsed_cpl, req_cpl_bytes, cpl_name = _parse_request_cpl(req)
    cpl_bytes_used, cpl_name_used = req_cpl_bytes, cpl_name
    if parsed_cpl is None and not bool(req.get("cplCleared")):
        with _LOCK:
            active_entry = _active_entry()
            ac = _active_cpl_for_entry(active_entry, snapshot if isinstance(snapshot, dict) else None)
            if ac and isinstance(ac.get("bytes"), (bytes, bytearray)):
                try:
                    parsed_cpl = parse_cpl_bytes(bytes(ac["bytes"]), str(ac.get("fileName") or "cpl.csv"))
                    cpl_bytes_used = bytes(ac["bytes"])
                    cpl_name_used = str(ac.get("fileName") or "cpl.csv")
                except Exception:
                    parsed_cpl = None
                    _invalidate_active_cpl(active_entry, "活动 CPL 解析缓存失效，请重新上传/检查")
    if parsed_cpl is not None and (not isinstance(snapshot, dict) or not snapshot.get("boards")):
        # 没快照时无法做坐标验证；仍按原逻辑把 CPL 交给预检/资格判断为 UNVERIFIED/阻断
        pass

    vid = str(result.get("verificationId") or "").strip()
    verify_result: Optional[Dict[str, Any]] = None
    if vid:
        with _LOCK:
            verify_result = _VERIFY_RESULTS.get(vid)
            current_entry = _active_entry()
            # 任务 03/04：交付包只能引用绑定当前会话/当前工作版本、仍未过期的参数核对结果
            if verify_result is not None and current_entry is not None and not _verify_matches_current(
                verify_result, items, bom_text_req or session_text,
                working_version_id=_entry_version_id(current_entry),
                entry=current_entry,
                require_version_binding=True,
            ):
                verify_result = None

    supply = req.get("supply") if isinstance(req.get("supply"), dict) else None
    if supply is None and session_supply.get("enabled"):
        supply = session_supply

    mode = str(req.get("mode") or req.get("packageMode") or "production").strip().lower()
    if mode not in ("production", "internal"):
        raise ValueError("mode 只能是 production（对外生产交付包）或 internal（内部工程完整包）")
    # 上一版本 BOM（可选）：用于 05_工程变更/版本对比报告.html
    previous_items = None
    previous_bom_name = ""
    prev_text = str(req.get("previousBomText") or "")
    if prev_text.strip():
        prev_name = str(req.get("previousBomName") or "上一版本BOM.csv")
        previous_items = _parse_items_from_text(prev_text, prev_name)
        previous_bom_name = prev_name
    # 变更记录：显式 changeRecord 优先，其次会话最近一次修复记录；否则交付包生成预览记录
    if isinstance(req.get("changeRecord"), dict):
        fix_record = req.get("changeRecord")
    elif isinstance(session_fix_record, dict):
        fix_record = session_fix_record
    else:
        fix_record = None
    basis_ok, basis_reason = _basis_still_current(package_basis_ctx)
    if not basis_ok:
        raise ValueError(
            "生成交付包期间项目状态已变化（" + basis_reason + "），本次交付包已取消；请重新预检后再打包"
        )
    data, manifest = build_delivery_zip(
        result,
        items,
        bom_text=bom_text,
        bom_name=bom_name,
        snapshot=snapshot,
        cpl=parsed_cpl,
        verify_result=verify_result,
        supply=supply,
        pcb_export=pcb_export,
        source_meta=req.get("sourceMeta") if isinstance(req.get("sourceMeta"), dict) else req.get("source_meta"),
        mode=mode,
        boards=int(req.get("boards") or 1),
        rule_pack=rule_pack,
        fix_record=fix_record,
        previous_items=previous_items,
        previous_bom_name=previous_bom_name,
        bom_version=dict(result.get("bomVersion") or session_version),
    )
    # 任务 03：构建完成后再复核一次，若打包期间发生修复/撤销/重新导入/快照更新，丢弃本次结果
    basis_ok, basis_reason = _basis_still_current(package_basis_ctx)
    if not basis_ok:
        raise ValueError(
            "生成交付包期间项目状态已变化（" + basis_reason + "），本次交付包已取消；请重新预检后再打包"
        )
    project = (manifest.get("project") or {}).get("name") or ""
    # HTTP 头只允许 ASCII，文件名保留字母/数字，其余替换为下划线
    stem = "".join(ch if (ch.isascii() and (ch.isalnum() or ch in "-_")) else "_" for ch in (project or "EasyBOM"))
    stem = "_".join(part for part in stem.split("_") if part)[:40] or "EasyBOM"
    if mode == "internal":
        # P0-02：内部审计/诊断包使用明确命名，避免与正式生产包混淆
        filename = f"EasyBOM_{stem}_INTERNAL_REVIEW.zip"
    else:
        filename = f"{stem}_{mode}_v{manifest.get('toolVersion') or ''}.zip"
    return data, manifest, filename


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


def finding_id(issue: AuditIssue) -> str:
    """问题稳定 ID：同一规则/位号/行/文案生成同一 ID，供人工反馈与回归沉淀引用。"""
    raw = "|".join([
        issue.rule,
        ",".join(sorted(str(x).strip().upper() for x in issue.designators)),
        str(issue.row_number or 0),
        issue.message or "",
    ])
    return "F-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8].upper()


def _issue_payload(issue: AuditIssue) -> Dict[str, Any]:
    return {
        "findingId": finding_id(issue),
        "level": issue.level,
        "rule": issue.rule,
        "ruleTitle": rule_title(issue.rule),
        "action": rule_action(issue.rule),
        "designators": issue.designators,
        "message": issue.message,
        "suggestion": issue.suggestion,
        "row": issue.row_number,
    }


def _lcsc_progress(done: int, total: int, part: str) -> None:
    """大 BOM 的立创查询在服务控制台刷进度；页面在请求结束时一次性拿到结果。"""
    if total >= 20 and (done % 10 == 0 or done >= total):
        print(f"[easybom] 立创商城查询 {done}/{total}（当前 {part}）", flush=True)


def _audit_with_supply(items: List[BomItem], lcsc: bool, rule_pack: str = ""):
    """跑规则；lcsc=True 时接立创商城实时数据源，返回 ``(issues, supply 摘要)``。

    默认 False 与接入前完全一致：不建 provider、不联网、不出现供应链规则问题。
    查询结束后无论成功失败都 close，把本机缓存落盘。
    """
    total_parts = len(collect_part_numbers(items))
    provider = None
    if lcsc:
        from .lcsc import LcscProvider

        provider = LcscProvider(progress=_lcsc_progress)
    try:
        issues = audit_items(items, provider=provider, rule_pack=rule_pack)
        if provider is not None:
            supply = {
                "enabled": True,
                "source": provider.name,
                "status": provider.status_line(total_parts),
                "parts": total_parts,
            }
            coverage_fn = getattr(provider, "coverage", None)
            if callable(coverage_fn):
                try:
                    supply["coverage"] = coverage_fn(total_parts)
                except Exception:
                    supply["coverage"] = {}
            quote_fn = getattr(provider, "quotes", None)
            if callable(quote_fn):
                try:
                    raw_quotes = quote_fn() or {}
                    wanted = {p.upper() for p in collect_part_numbers(items)}
                    supply["quotes"] = {k: v for k, v in raw_quotes.items() if k in wanted}
                except Exception:
                    supply["quotes"] = {}
        else:
            supply = {"enabled": False, "source": "", "status": "", "parts": total_parts}
    finally:
        if provider is not None:
            try:
                provider.close()
            except Exception:
                pass
    return issues, supply


def build_payload(
    items: List[BomItem],
    issues: List[AuditIssue],
    source: str,
    mode: Any = ai_adapter.MODE_OFFLINE,
    batch_size: int = 12,
    max_batches: int = 30,
    supply: Optional[Dict[str, Any]] = None,
    rule_pack: str = "",
    context: Optional[Dict[str, Any]] = None,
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
        "autoEngine": "",
    }

    if issues and resolved == ai_adapter.MODE_PASTE:
        # 网页版模式先生成提示词；页面点击「一键 AI 分析」后会调用 /api/ai/web
        # 自动打开 DeepSeek 网页版并抓回表格，不再让用户手动复制粘贴。
        prompt = ai_adapter.build_prompt_pack(issues, source, items)
        cost = ai_adapter.estimate_cost(len(prompt))
        has_key = bool(ai_adapter._providers())
        if has_key:
            # 有 Key 时点一下会走 API 直连，按估算的输入量先给出量级（以账单为准）
            cost["baseline"] = "已配置 API Key：直接调用模型，按实际用量计费（估算值，以账单为准）"
        else:
            # 没有 Key 时走 DeepSeek 网页版：本机确实不花钱，token 由平台承担
            cost["yuan"] = 0.0
            cost["baseline"] = "DeepSeek 网页版一键分析：本机不产生 API 费用（token 由平台承担）"
        ai_payload.update({
            "prompt": prompt,
            "cost": cost,
            "autoEngine": "api" if has_key else "web",
            "note": "检测到本机已配置 API Key：点「一键 AI 分析」会直接调用模型出表；"
                    "没有 Key 时自动改用 DeepSeek 网页版 0 元分析。",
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
        "auditId": "",
        "context": dict(context or {}),
        "ruleset": ruleset_info(),
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "counts": counts,
        "issues": [_issue_payload(i) for i in issues],
        "items": [_item_payload(i) for i in items],
        "ai": ai_payload,
        "order": order_plan(items, source, 1, ((supply or {}).get("quotes") or {})),
        "fix": build_fix_plan(items, issues),
        "rulePack": describe_pack(rule_pack),
        "supply": supply or {
            "enabled": False,
            "source": "",
            "status": "",
            "parts": len(collect_part_numbers(items)),
        },
    }


def audit_bytes(data: bytes, name: str, mode: Any = ai_adapter.MODE_OFFLINE,
                batch_size: int = 12, max_batches: int = 30,
                lcsc: bool = False, rule_pack: str = "",
                context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按文件字节审计：写临时文件后走与 CLI 完全相同的 load_bom 解析链路。

    ``lcsc=True`` 时额外连立创商城实时核对供应链（免 Key，匿名额度有限），
    默认 False 保持纯离线、零联网。
    """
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
        raw_issues, supply = _audit_with_supply(items, lcsc, rule_pack)
        issues = _filter_issues(raw_issues)
    payload = build_payload(items, issues, name, mode, batch_size, max_batches,
                            supply=supply, rule_pack=rule_pack, context=context)
    text = data.decode("utf-8", "ignore") if suffix in {".csv", ".txt", ".tsv"} else ""
    _store_session(name, items, issues, payload, text, supply=supply, lcsc=bool(lcsc),
                   rule_pack=rule_pack, context=context)
    return payload


def audit_text(text: str, name: str = "粘贴的BOM", mode: Any = ai_adapter.MODE_OFFLINE,
               batch_size: int = 12, max_batches: int = 30,
               lcsc: bool = False, rule_pack: str = "",
               context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return audit_bytes(text.encode("utf-8"), name or "粘贴的BOM.csv", mode, batch_size,
                       max_batches, lcsc=lcsc, rule_pack=rule_pack, context=context)


def latest_payload() -> Optional[Dict[str, Any]]:
    """最近一次审计结果；扩展刚发完 BOM、iframe 立刻来取的就是它。"""
    return _current().get("payload")


def _verification_scope() -> str:
    """参数核对结果的隔离键：同一浏览器多标签页按 X-EasyBOM-Audit-Id 分开存。"""
    return str(getattr(_REQ, "audit_id", "") or "").strip()


def _verification_session_ctx() -> Dict[str, Any]:
    """锁内抓取本次核对依据的会话 / 工作版本快照（任务 B）。

    参数核对是纯计算，可能持续数秒；期间用户可能自动修复、撤销或重新导入，
    使当前会话的工作版本发生变化。旧实现“锁外计算、锁内按当时的会话登记”，
    会把旧 BOM 的核对结果写成新版本的有效结果。这里固定计算所依据的版本，
    登记时再校验一次。
    """
    with _LOCK:
        entry = _active_entry()
        # 任务 03：深拷贝物料快照，防止后续修复/撤销流程原地修改 item 时影响本次计算依据；
        # 工程快照对象在同步时整体替换而非原地修改，保存引用用于身份校验即可。
        return {
            "entry": entry,
            "auditId": str((entry or {}).get("auditId") or ""),
            "versionId": _entry_version_id(entry),
            "versionMeta": copy.deepcopy((entry or {}).get("workingVersion") or {}) if entry is not None else {},
            "scope": _verification_scope(),
            "items": copy.deepcopy(list((entry or {}).get("items") or [])),
            "text": str((entry or {}).get("text") or ""),
            "name": str((entry or {}).get("name") or "当前BOM.csv"),
            "snapshot": (entry or {}).get("projectSnapshot"),
            "snapshotRef": (entry or {}).get("projectSnapshot"),
        }


def _basis_still_current(ctx: Dict[str, Any]) -> Tuple[bool, str]:
    """锁内核对：当前活动会话、工作版本与工程快照是否仍是 ctx 捕获的那一份。

    任务 03：预检/一致性计算完成后，保存 latest 结果或进入打包前必须调用，
    避免把旧版本的检查结果写进新会话。
    """
    entry = ctx.get("entry")
    if entry is None:
        return True, ""
    with _LOCK:
        if _active_entry() is not entry:
            return False, "审计会话已切换"
        if _entry_version_id(entry) != str(ctx.get("versionId") or ""):
            return False, "BOM 工作版本已变化（自动修复/撤销/重新导入）"
        if entry.get("projectSnapshot") is not ctx.get("snapshotRef"):
            return False, "工程快照已更新"
    return True, ""


def _text_matches_session(ctx: Dict[str, Any], text: str, name: str = "BOM.csv") -> bool:
    """判断请求携带的 BOM 文本是否就是当前会话的工作版本（任务 D）。

    前端默认会把当前 BOM 文本一起提交；只有确认文本等于当前工作版本，
    才能把核对结果绑定为会话当前证据，否则只作为独立文本证据。
    """
    if ctx.get("entry") is None or not str(text or "").strip():
        return False
    session_text = str(ctx.get("text") or "")
    if session_text and _text_bom_hash(text) == _text_bom_hash(session_text):
        return True
    try:
        parsed = _parse_items_from_text(text, name)
    except Exception:
        return False
    # 任务 04：改用基于有效 BOM 字段的内容摘要，而不是只哈希 raw 行的 _items_source_hash。
    # 数量写法修复（2 个 → 2）会改变 quantity_raw，旧文本 V1 与当前工作版本 V2 摘要不同，
    # 不会被误认成当前工作版本（哪怕 raw 来源哈希恰好相同）。
    ctx_items = ctx.get("items") or []
    if not ctx_items:
        return False
    return _items_content_hash(parsed) == _items_content_hash(ctx_items)


def _register_verification(result: Dict[str, Any], ctx: Dict[str, Any], *,
                           bind_entry: bool) -> Dict[str, Any]:
    """锁内登记核对结果；会话或工作版本已变化时只保留证据，不登记为当前有效结果。

    ``bind_entry=False`` 表示这次核对基于独立文本（无法确认与当前工作版本一致），
    只作为可检索证据，不覆盖会话的 lastVerificationId。
    """
    global _VERIFY_SEQ
    with _LOCK:
        _VERIFY_SEQ += 1
        verification_id = f"VF-{_VERIFY_SEQ:04d}"
        result["verificationId"] = verification_id
        result["auditId"] = ctx.get("scope", "")
        result["sessionAuditId"] = ctx.get("auditId", "")
        entry = ctx.get("entry")
        same_entry = entry is not None and _active_entry() is entry
        same_version = bool(same_entry and _entry_version_id(entry) == ctx.get("versionId"))
        # 任务 03：登记时同时核对工程快照身份（预检/核对期间快照被同步更新也不能当旧版本证据）
        same_snapshot = bool(same_entry and entry.get("projectSnapshot") is ctx.get("snapshotRef"))
        for ev in result.get("evidence") or []:
            ev["verificationId"] = verification_id
            ev["auditId"] = ctx.get("scope", "")
        result["registeredAsCurrent"] = bool(bind_entry and same_version and same_snapshot)
        if bind_entry and not (same_version and same_snapshot) and entry is not None:
            # 计算期间 BOM 或工程快照已变化：结果仍然保留（可追溯这次到底算了什么），
            # 但不能成为当前版本的有效证据，也不能覆盖新版本已有的核对结果。
            result["stale"] = True
            reasons: List[str] = []
            if not same_entry:
                reasons.append("核对期间审计会话已切换")
            elif not same_version:
                reasons.append("核对期间 BOM 工作版本已变化（自动修复/撤销/重新导入）")
            elif not same_snapshot:
                reasons.append("核对期间工程快照已更新")
            result["staleReasons"] = reasons
        _VERIFY_RESULTS[verification_id] = result
        if result["registeredAsCurrent"]:
            _VERIFY_LATEST[ctx.get("scope", "")] = verification_id
            entry["lastVerificationId"] = verification_id
            entry["verificationInvalidated"] = False
            entry["parameterVerificationStale"] = False
        elif entry is None:
            # 无会话的独立核对：保持“最近一次结果”可检索的旧行为
            _VERIFY_LATEST[ctx.get("scope", "")] = verification_id
        # 只保留最近 5 次，避免服务长跑时内存积累整份证据链
        while len(_VERIFY_RESULTS) > 5:
            oldest = next(iter(_VERIFY_RESULTS))
            _VERIFY_RESULTS.pop(oldest, None)
            for key, value in list(_VERIFY_LATEST.items()):
                if value == oldest:
                    _VERIFY_LATEST.pop(key, None)
    return result


def run_parameter_verification(req: Dict[str, Any]) -> Dict[str, Any]:
    """执行 /api/verify：在请求体给 bomText 或复用当前审计会话的物料。

    v0.6.1：除 JSON 对象/字符串外，还支持 ``catalogFileBase64`` + ``catalogName``
    上传 CSV/XLSX/JSON 目录；``reuseSupply=True`` 时复用当前审计会话的供应链缓存结果。
    """
    from .catalog import catalog_entries_from_lcsc_cache, catalog_payload_from_bytes
    from .verify import ParameterCatalog, verify_bom_text, verify_items

    raw_catalog: Any = req.get("catalog")
    if isinstance(raw_catalog, str) and not raw_catalog.strip():
        raw_catalog = None
    if raw_catalog is None:
        raw_catalog = req.get("catalogText")
    catalog_filename = str(req.get("catalogName") or "catalog.json")
    catalog_payload: Optional[Dict[str, Any]] = None
    if isinstance(raw_catalog, str):
        raw_catalog = raw_catalog.strip()
        if raw_catalog and raw_catalog[:1] not in "{[":
            # 兼容直接传 CSV 文本的情况
            catalog_payload = catalog_payload_from_bytes(raw_catalog.encode("utf-8"), catalog_filename)
            raw_catalog = catalog_payload
        elif raw_catalog:
            try:
                raw_catalog = json.loads(raw_catalog)
            except json.JSONDecodeError as exc:
                raise ValueError(f"参数目录不是合法 JSON：{exc}") from exc
    if raw_catalog is None and req.get("catalogFileBase64"):
        try:
            data = base64.b64decode(str(req.get("catalogFileBase64")))
        except Exception as exc:
            raise ValueError(f"参数目录文件解码失败：{exc}") from exc
        catalog_payload = catalog_payload_from_bytes(data, catalog_filename)
        raw_catalog = catalog_payload
    if raw_catalog is None:
        raise ValueError("请提供参数目录（JSON/CSV/XLSX 文件或 catalog/catalogText）")
    if not isinstance(raw_catalog, (dict, list)):
        raise ValueError("参数目录应为 JSON 对象或数组")

    params = req.get("params")
    if isinstance(params, str):
        params = params.strip()
        if params:
            try:
                params = json.loads(params)
            except json.JSONDecodeError as exc:
                raise ValueError(f"要求参数不是合法 JSON：{exc}") from exc
        else:
            params = None
    if params is not None and not isinstance(params, dict):
        raise ValueError("要求参数应为 JSON 对象")
    if isinstance(params, dict) and isinstance(params.get("requirements"), dict):
        params = params["requirements"]

    # 保持原始请求内容用于哈希绑定；复用供应链时把缓存条目并入目录
    catalog_hash_source = json.dumps(raw_catalog, ensure_ascii=False, sort_keys=True, default=str)
    if isinstance(raw_catalog, dict) and isinstance(raw_catalog.get("entries"), list):
        normalized_entries = list(raw_catalog["entries"])
    elif isinstance(raw_catalog, dict):
        normalized_entries = [dict(v, supplier_pn=k) if isinstance(v, dict) else v
                              for k, v in raw_catalog.items() if isinstance(v, dict)]
    elif isinstance(raw_catalog, list):
        normalized_entries = list(raw_catalog)
    else:
        normalized_entries = []
    if _truthy(req.get("reuseSupply")):
        with _LOCK:
            session_items = list(_current().get("items") or [])
        pns = []
        for it in session_items:
            pn = str(getattr(it, "supplier_pn", "") or "").strip()
            if pn:
                pns.append(pn)
        reused = catalog_entries_from_lcsc_cache(pns)
        if isinstance(raw_catalog, dict):
            raw_catalog = dict(raw_catalog)
            raw_catalog["entries"] = list(normalized_entries) + reused
            raw_catalog["source"] = str(raw_catalog.get("source") or "") + "；已复用供应链查询结果"
        else:
            raw_catalog = {"name": catalog_filename.rsplit(".", 1)[0],
                           "source": "页面上传参数目录；已复用供应链查询结果",
                           "entries": list(normalized_entries) + reused}
    catalog = ParameterCatalog.from_obj(
        raw_catalog,
        name=str(req.get("catalogName") or "页面上传参数目录"),
        source="页面上传参数目录" if catalog_payload else "页面上传 JSON 参数目录",
    )
    text = str(req.get("bomText") or "").strip()
    # 任务 B：计算前先固定本次核对依据的会话与工作版本，计算完成后再校验是否仍然一致
    ctx = _verification_session_ctx()
    bind_entry = False
    if text:
        name = str(req.get("name") or "粘贴的BOM.csv")
        bom_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        # 前端默认会把当前 BOM 文本一起提交；只有确认这段文本就是当前工作版本时，
        # 才把结果登记为会话当前证据（否则只作为独立文本证据保存）。
        if ctx["entry"] is not None:
            bind_entry = _text_matches_session(ctx, text, name)
        result = verify_bom_text(text, catalog, params, name=name)
    else:
        # 直接复用会话物料：必须用同一份快照计算，避免计算期间工作版本被替换
        items = list(ctx.get("items") or [])
        if not items:
            raise ValueError("还没有审计结果，请先导入并审计 BOM，或提供 bomText")
        name = str(req.get("name") or (_current().get("name") or "当前BOM"))
        bom_hash = _items_source_hash(items)
        bind_entry = ctx["entry"] is not None
        result = verify_items(items, catalog, params, name=name)

    catalog_hash = hashlib.sha256(catalog_hash_source.encode("utf-8")).hexdigest()[:16]
    result["createdAt"] = result.get("generatedAt") or ""
    result["sourceBomHash"] = bom_hash
    result["sourceCatalogHash"] = catalog_hash
    result["rulesetVersion"] = "1.0"
    result["parserVersion"] = "0.6.1"
    if bind_entry:
        # 把核对结果绑定到计算时的工作版本 ID，防止“只改数量文本但来源哈希不变”时被误复用
        result["workingVersionId"] = ctx.get("versionId", "")
    return _register_verification(result, ctx, bind_entry=bind_entry)


def latest_verification() -> Optional[Dict[str, Any]]:
    """当前标签页最近一次参数核对结果；当前会话已失效时不回退旧结果。"""
    with _LOCK:
        entry = _active_entry()
        if entry is not None:
            vid = str(entry.get("lastVerificationId") or "")
            # 任务 C：只认“本会话 + 本工作版本”的核对结果。
            # 旧实现会在没有结果时回退到 _VERIFY_LATEST 的任意最近一条，
            # 造成工程 B（甚至还没核对过）看到工程 A 的核对证据。
            if not vid or entry.get("verificationInvalidated"):
                return None
            result = _VERIFY_RESULTS.get(vid)
            if not isinstance(result, dict):
                return None
            # 任务 03/04：latest 只返回未被标 stale、仍绑定当前工作版本的结果
            if result.get("stale") is True or result.get("registeredAsCurrent") is False:
                return None
            if str(result.get("workingVersionId") or "") != str(entry.get("workingVersion", {}).get("versionId") or ""):
                return None
            return result if _verification_belongs_to_session(result, entry) else None
        vid = _VERIFY_LATEST.get(_verification_scope(), "")
        return _VERIFY_RESULTS.get(vid) if vid else None


def get_verification(verification_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        return _VERIFY_RESULTS.get(str(verification_id or "").strip())


def find_verification_evidence(evidence_id: str, *, verification_id: str = "",
                               audit_scope: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """按证据编号查单条证据；指定 verificationId 时严格只在该次结果内查找。"""
    target = str(evidence_id or "").strip().upper()
    if not target:
        return None
    with _LOCK:
        if verification_id:
            result = _VERIFY_RESULTS.get(str(verification_id).strip())
            results = [result] if result else []
        elif audit_scope is not None and audit_scope:
            # 旧接口带当前标签页上下文：只在该标签页的结果里找，找不到再回退全局最近
            results = [r for r in reversed(list(_VERIFY_RESULTS.values()))
                       if str(r.get("auditId") or "") == audit_scope]
            if not results:
                results = list(reversed(list(_VERIFY_RESULTS.values())))
        else:
            results = list(reversed(list(_VERIFY_RESULTS.values())))
        for result in results:
            for ev in result.get("evidence") or []:
                if str(ev.get("evidenceId", "")).upper() == target:
                    return dict(ev)
    return None


def set_order_url(url: str) -> None:
    global _ORDER_URL
    with _LOCK:
        _ORDER_URL = url


def get_order_url() -> str:
    with _LOCK:
        return _ORDER_URL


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


def save_download_bytes(name: str, data: bytes) -> str:
    """二进制导出（Word 报告）：与文本版同样的「不覆盖同名」规则。"""
    allowed = {".docx", ".xlsx", ".pdf", ".zip", ".png"}
    base = Path(str(name or "easybom-export.bin").replace("\\", "/")).name or "easybom-export.bin"
    if Path(base).suffix.lower() not in allowed:
        base += ".bin"

    folder = _download_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / base
    if target.exists():
        stem, suffix = target.stem, target.suffix
        for index in range(2, 100):
            candidate = folder / f"{stem}-{index}{suffix}"
            if not candidate.exists():
                target = candidate
                break
    target.write_bytes(data)
    return str(target)


def _report_stem() -> str:
    """报告文件名的主干：优先用工程/BOM 名，去掉扩展名与非法字符。"""
    name = _current().get("name") or "BOM"
    stem = Path(str(name).replace("\\", "/")).stem or "BOM"
    cleaned = "".join(ch for ch in stem if ch not in '\\/:*?"<>|').strip()
    return cleaned or "BOM"


def build_report(fmt: str = "html") -> str:
    """按当前会话生成报告文件，返回落盘路径。

    HTML 用 ``skip_ai``：页面里已经有一份模型结论，导出时再调一次既费钱也可能措辞不同。
    """
    with _LOCK:
        items = list(_current().get("items") or [])
        issues = list(_current().get("issues") or [])
        name = _current().get("name") or ""
        supply_status = str((_current().get("supply") or {}).get("status") or "")
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")

    stem = _report_stem()
    if (fmt or "html").lower() == "docx":
        # 延迟导入：装不上 python-docx 时不影响其它功能
        from . import report_docx

        document = report_docx.build_audit_docx(items, issues, name, supply_status)
        buffer = io.BytesIO()
        document.save(buffer)
        return save_download_bytes(f"{stem}-审计报告.docx", buffer.getvalue())

    from . import report_html

    html = report_html.build_audit_html(items, issues, name, supply_status, skip_ai=True)
    return save_download(f"{stem}-审计报告.html", html)


def config_payload() -> Dict[str, Any]:
    """返回给页面的配置视图：Key 只回「有没有」，不回明文。"""
    saved = userconfig.ai_settings()
    key = (os.getenv("EASYBOM_AI_API_KEY", "") or saved.get("api_key", "")).strip()
    return {
        "ai": {
            "provider": (os.getenv("EASYBOM_AI_PROVIDER", "") or saved.get("provider", "")).strip(),
            "base_url": (os.getenv("EASYBOM_AI_BASE_URL", "") or saved.get("base_url", "")).strip(),
            "model": (os.getenv("EASYBOM_AI_MODEL", "") or saved.get("model", "")).strip(),
            "has_key": bool(key),
            "masked": (key[:4] + "…" + key[-4:]) if len(key) >= 12 else ("已配置" if key else ""),
            "source": "环境变量" if os.getenv("EASYBOM_AI_API_KEY") else ("配置文件" if key else ""),
        },
        "rules": {"disabled": userconfig.disabled_rules()},
        "configPath": str(userconfig.config_path()),
    }


def save_config(req: Dict[str, Any]) -> Dict[str, Any]:
    if isinstance(req.get("ai"), dict):
        values = dict(req["ai"])
        # 空 key 表示「不要改」，否则页面上每次保存都会把已存 Key 抹掉
        if not str(values.get("api_key") or "").strip():
            values.pop("api_key", None)
        userconfig.update_ai(values)
    if "disabled" in req:
        userconfig.update_rules(req.get("disabled"))
    return config_payload()


def rules_catalog() -> Dict[str, Any]:
    """规则清单：页面上的开关列表用它渲染。"""
    disabled = set(userconfig.disabled_rules())
    rows = [{"id": rule_id, "title": rule_title(rule_id), "level": level,
             "disabled": rule_id in disabled}
            for rule_id, level in RULESET_LEVELS.items()]
    rows.sort(key=lambda row: ({"Error": 0, "Warning": 1, "Info": 2}.get(row["level"], 3), row["id"]))
    return {"rules": rows, "disabled": sorted(disabled), "ruleset": ruleset_info()}


def diff_last_two() -> Dict[str, Any]:
    """同一工程最近两次审计的改版对比。

    改版评审的真实流程就是「改之前审一次、改之后再审一次」，所以对比基线取同一个
    工程名的上一次结果，而不是让用户再拖一个文件——少一步操作，少一次拿错版本。
    """
    with _LOCK:
        key = _CURRENT.get("key", "")
        history = list(_HISTORY.get(key) or [])
    if len(history) < 2:
        raise ValueError("这个工程只审过一次；改版对比需要同一工程先后审两次（例如改版前后各审一次）")

    before, after = history[-2], history[-1]
    result = diff_items(before["items"], after["items"])
    return {
        "before": {"name": before["name"], "at": before["at"], "rows": len(before["items"])},
        "after": {"name": after["name"], "at": after["at"], "rows": len(after["items"])},
        "added": [_item_payload(item) for item in result.added_items],
        "removed": [_item_payload(item) for item in result.removed_items],
        "changed": result.changed_items,
        "risks": result.risks,
        "riskCounts": result.risk_counts(),
    }


def _num_text(value: float) -> str:
    """数量输出：整数不带小数点，小数最多保留 3 位，避免 CSV 里出现 2.0。"""
    rounded = round(float(value or 0), 3)
    if abs(rounded - round(rounded)) < 1e-9:
        return str(int(round(rounded)))
    return f"{rounded:.3f}".rstrip("0").rstrip(".")


def _ref_sort_key(text: str) -> Tuple[str, int]:
    # R10 排在 R9 后面：按字母前缀 + 数字排序，避免字符串排序把 R10 插到 R2 前
    head = text.rstrip("0123456789")
    tail = text[len(head):]
    return (head, int(tail) if tail.isdigit() else 0)


def _order_merge_rows(items: List[BomItem]) -> Tuple[List[Dict[str, Any]], int, int]:
    """把当前工程 BOM 归并成「一套完整板」的下单清单。

    - 同料合并：优先按立创编号、其次制造商料号，再退回 值+封装；
    - 不贴（DNP/NC）的行不进入下单清单，返回剔除行数；
    - 单套用量 = 该行数量（数量为空时按位号个数兜底）；数量为 0 的行剔除并计数。
    """
    merged: Dict[str, Dict[str, Any]] = {}
    skipped_dnp = 0
    skipped_zero = 0
    for item in items:
        if (item.assembly_status or "").lower() == "dnp":
            skipped_dnp += 1
            continue
        refs = sorted(dict.fromkeys(item.designators or []), key=_ref_sort_key)
        qty = item.quantity if item.quantity is not None else len(refs)
        try:
            qty = float(qty or 0)
        except (TypeError, ValueError):
            qty = float(len(refs))
        if qty <= 0:
            skipped_zero += 1
            continue
        spn = (item.supplier_pn or "").strip()
        mpn = (item.mpn or "").strip()
        desc = (item.comment or item.value or "").strip()
        if spn:
            key = "spn:" + spn.upper()
        elif mpn:
            key = "mpn:" + mpn.upper()
        else:
            key = "desc:" + desc.lower() + "|" + (item.footprint or "").strip().lower()
        row = merged.get(key)
        if row is None:
            row = {
                "designators": refs,
                "comment": item.comment or "",
                "value": item.value or "",
                "footprint": item.footprint or "",
                "mpn": mpn,
                "supplier_pn": spn,
                "category": item.category or "",
                "unitQty": 0.0,
            }
            merged[key] = row
        else:
            row["designators"] = sorted(dict.fromkeys(row["designators"] + refs), key=_ref_sort_key)
            row["comment"] = row["comment"] or item.comment or ""
            row["value"] = row["value"] or item.value or ""
            row["footprint"] = row["footprint"] or item.footprint or ""
            row["mpn"] = row["mpn"] or mpn
            row["supplier_pn"] = row["supplier_pn"] or spn
            row["category"] = row["category"] or item.category or ""
        row["unitQty"] += qty
    rows = list(merged.values())
    for row in rows:
        qty = row["unitQty"]
        row["unitQty"] = int(round(qty)) if abs(qty - round(qty)) < 1e-9 else round(qty, 3)
        row["designators"] = " ".join(row["designators"])
    return rows, skipped_dnp, skipped_zero


def order_plan(items: List[BomItem], name: str = "", boards: int = 1,
               quotes: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """打样下单计划：默认 1 套（1 块完整板），套数只影响需求数量。

    ``quotes`` 来自供应链校验（立创商城已核对料号）：有报价的行附带参考单价、
    起订量、预计采购量与小计；没有报价的行留空，前端显示「以立创页面为准」。
    """
    try:
        boards = int(boards or 1)
    except (TypeError, ValueError):
        boards = 1
    boards = max(1, min(100, boards))
    quotes = quotes or {}
    rows, skipped_dnp, skipped_zero = _order_merge_rows(items)
    placements = sum(float(r["unitQty"] or 0) for r in rows)
    out_rows = []
    quoted_parts = 0
    estimated_total = 0.0
    for row in rows:
        unit = float(row["unitQty"] or 0)
        need = unit * boards
        need_val = int(round(need)) if abs(need - round(need)) < 1e-9 else round(need, 3)
        quote = quotes.get((row["supplier_pn"] or "").upper()) or {}
        price = quote.get("price")
        moq = quote.get("moq")
        buy_qty = None
        subtotal = None
        if price is not None:
            quoted_parts += 1
            try:
                buy = max(need, float(moq or 0))
                buy_qty = int(round(buy)) if abs(buy - round(buy)) < 1e-9 else round(buy, 3)
                subtotal = round(float(price) * float(buy), 4)
                estimated_total += float(subtotal)
            except (TypeError, ValueError):
                pass
        stock = quote.get("stock")
        lifecycle = str(quote.get("lifecycle") or "")
        risk = ""
        if lifecycle in {"eol", "nrnd"}:
            risk = "lifecycle"
        elif stock is not None and buy_qty is not None and float(stock) < float(buy_qty):
            risk = "stock"
        elif not quote:
            risk = ""
        out_rows.append({
            **row,
            "needQty": need_val,
            "price": price,
            "moq": moq,
            "buyQty": buy_qty,
            "subtotal": subtotal,
            "stock": stock,
            "lifecycle": lifecycle,
            "alternatives": quote.get("alternatives"),
            "url": quote.get("url") or "",
            "risk": risk,
            "leadTimeDays": quote.get("leadTimeDays"),
        })
    total_need = placements * boards
    risk_parts = sum(1 for r in out_rows if r.get("risk"))
    return {
        "name": name,
        "boards": boards,
        "uniqueParts": len(rows),
        "placementsPerBoard": int(round(placements)) if abs(placements - round(placements)) < 1e-9 else round(placements, 3),
        "totalPlacements": int(round(total_need)) if abs(total_need - round(total_need)) < 1e-9 else round(total_need, 3),
        "skippedDnp": skipped_dnp,
        "skippedZero": skipped_zero,
        "quotedParts": quoted_parts,
        "riskParts": risk_parts,
        "estimatedTotal": round(estimated_total, 2) if quoted_parts else None,
        "rows": out_rows,
    }


def current_order_plan(boards: Any = 1) -> Dict[str, Any]:
    with _LOCK:
        entry = _current()
        items = list(entry.get("items") or [])
        name = entry.get("name") or ""
        quotes = dict(((entry.get("supply") or {}).get("quotes")) or {})
    return order_plan(items, name, boards, quotes)


def order_bom_csv(boards: Any = 1) -> str:
    """导出下单用 BOM：只留采购要看的列，同料合并，位号按自然序。

    ``boards`` 是打样套数，默认 1 套（一块完整工程板）；数量 = 单套用量 × 套数。
    用途不是替代 EDA 自己的导出，而是「审计完之后直接拿去下单」的那一份：
    剔除不贴（DNP）的料、同料合并、位号已排序，方便在立创商城配单页核对。
    """
    try:
        boards = int(boards or 1)
    except (TypeError, ValueError):
        boards = 1
    boards = max(1, min(100, boards))
    with _LOCK:
        items = list(_current().get("items") or [])
    if not items:
        return ""
    rows, _skipped_dnp, _skipped_zero = _order_merge_rows(items)

    def _cell(value: Any) -> str:
        text = "" if value is None else str(value)
        return '"' + text.replace('"', '""') + '"' if any(c in text for c in ',"\n') else text

    header = ["Comment", "Designator", "Footprint", "Quantity", "Manufacturer Part", "Supplier Part", "Category"]
    lines = [",".join(header)]
    for row in rows:
        need = float(row["unitQty"] or 0) * boards
        lines.append(",".join([
            _cell(row["comment"] or row["value"] or ""),
            _cell(row["designators"]),
            _cell(row["footprint"] or ""),
            _cell(_num_text(need)),
            _cell(row["mpn"] or ""),
            _cell(row["supplier_pn"] or ""),
            _cell(row["category"] or ""),
        ]))
    return "\ufeff" + "\r\n".join(lines)


def rerun_mode(mode: Any, batch_size: int = 12, max_batches: int = 30) -> Dict[str, Any]:
    """不重新解析 BOM，只按新模式重算 AI 部分（切三档模式用）。

    返回新的 payload 并写回会话；没有会话时报错，让页面提示「先做一次审计」。
    """
    with _LOCK:
        items = list(_current().get("items") or [])
        issues = list(_current().get("issues") or [])
        name = _current().get("name") or ""
        raw = _current().get("text") or ""
        supply = dict(_current().get("supply") or {})
        lcsc = bool(_current().get("lcsc"))
        rule_pack = str(_current().get("rule_pack") or "")
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    payload = build_payload(items, issues, name, mode, batch_size, max_batches, supply=supply, rule_pack=rule_pack)
    _store_session(name, items, issues, payload, raw, supply=supply, lcsc=lcsc, rule_pack=rule_pack)
    return payload


def rerun_rules() -> Dict[str, Any]:
    """规则开关变了以后，用同一份 BOM 原文重跑一遍（不用用户再拖一次文件）。

    原会话开过供应链校验就继续开着跑（立创结果有 24h 本机缓存，重跑不会重复烧额度）。
    """
    with _LOCK:
        text = _current().get("text") or ""
        name = _current().get("name") or ""
        payload = _current().get("payload") or {}
        lcsc = bool(_current().get("lcsc"))
        rule_pack = str(_current().get("rule_pack") or "")
    if not text:
        raise ValueError("这次审计没有留下 BOM 原文（例如读的是 XLSX），请重新拖一次文件")
    mode = (payload.get("ai") or {}).get("mode") or ai_adapter.MODE_OFFLINE
    return audit_text(text, name, mode, lcsc=lcsc, rule_pack=rule_pack)


def rerun_supply(enabled: bool) -> Dict[str, Any]:
    """开关供应链校验（立创商城实时查询）：用同一份 BOM 原文重算，不用重新上传。

    关闭时走纯离线（原供应链问题消失）；开启时联网核对（已缓存的料号直接命中）。
    """
    with _LOCK:
        text = _current().get("text") or ""
        name = _current().get("name") or ""
        payload = _current().get("payload") or {}
        rule_pack = str(_current().get("rule_pack") or "")
    if not text:
        raise ValueError("这次审计没有留下 BOM 原文（例如读的是 XLSX），请重新拖一次文件")
    mode = (payload.get("ai") or {}).get("mode") or ai_adapter.MODE_OFFLINE
    return audit_text(text, name, mode, lcsc=bool(enabled), rule_pack=rule_pack)


def current_fix_plan() -> Dict[str, Any]:
    """当前审计结果的一键修复建议（只读会话，不重新联网）。"""
    with _LOCK:
        items = list(_current().get("items") or [])
        issues = list(_current().get("issues") or [])
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    return build_fix_plan(items, issues)


def current_fixed_bom_csv(changes: Optional[List[str]] = None) -> str:
    """导出应用自动修复后的标准列 BOM（UTF-8 BOM）。

    ``changes`` 为 changeId 列表时只应用勾选项；省略且当前会话有最近一次
    `/api/fix/apply` 结果时优先返回该次结果，保证页面导出与修改记录一致。
    """
    with _LOCK:
        entry = _current()
        wv = entry.get("workingVersion") or {}
        if changes is None and wv.get("kind") in {"fixed", "undo", "recheck"} and entry.get("text"):
            return str(entry.get("text") or "")
        if changes is None and entry.get("lastFix"):
            return str(entry["lastFix"].get("csv") or "")
        items = list(entry.get("items") or [])
        issues = list(entry.get("issues") or [])
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    return fixed_bom_csv(items, build_fix_plan(items, issues), selected_ids=changes)


def current_fix_record(changes: Optional[List[str]] = None) -> Dict[str, Any]:
    """导出修复修改记录 JSON（schema 2.0；含自动修复前后值、规则、行号与人工项统计）。"""
    with _LOCK:
        entry = _current()
        if changes is None and entry.get("lastFix"):
            return dict(entry["lastFix"].get("record") or {})
        items = list(entry.get("items") or [])
        issues = list(entry.get("issues") or [])
        source = entry.get("name") or ""
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    plan = build_fix_plan(items, issues)
    csv_text = fixed_bom_csv(items, plan, selected_ids=changes)
    return fix_change_record(items, plan, source=source, selected_ids=changes, result_csv=csv_text)


def _change_id_list(raw: Any) -> Optional[List[str]]:
    """解析 changeIds：支持 list 或逗号分隔字符串；None 表示应用全部自动修复。"""
    if raw is None:
        return None
    if isinstance(raw, str):
        return [x.strip() for x in raw.split(",") if x.strip()]
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return None


def fix_preview() -> Dict[str, Any]:
    """生成当前审计结果的可视化修复计划（供页面勾选/预览，不改任何文件）。"""
    with _LOCK:
        entry = _current()
        items = list(entry.get("items") or [])
        issues = list(entry.get("issues") or [])
        source = entry.get("name") or ""
        audit_id = str(entry.get("auditId") or "")
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    plan = build_fix_plan(items, issues)
    plan["auditId"] = audit_id
    return {
        "source": source,
        "plan": plan,
        "auditId": audit_id,
        "schemaVersion": 2,
    }


def apply_fix(changes: Any = None) -> Dict[str, Any]:
    """按选中的 changeId 应用自动修复，返回修订 CSV 与修改记录；原件不改写。"""
    selected = _change_id_list(changes)
    with _LOCK:
        entry = _current()
        items = list(entry.get("items") or [])
        issues = list(entry.get("issues") or [])
        source = entry.get("name") or ""
        audit_id = str(entry.get("auditId") or "")
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    plan = build_fix_plan(items, issues)
    plan["auditId"] = audit_id
    csv_text = fixed_bom_csv(items, plan, selected_ids=selected)
    fixed_items = apply_fix_plan(items, plan, selected_ids=selected)
    record = fix_change_record(items, plan, source=source, selected_ids=selected,
                               result_csv=csv_text, audit_id=audit_id)
    with _LOCK:
        entry = _current_ref()
        version_meta = _set_working_version(
            entry, fixed_items, csv_text, "fixed", source=source, record=record,
        )
        entry["lastFix"] = {
            "record": record,
            "csv": csv_text,
            "items": list(fixed_items),
            "versionId": version_meta["versionId"],
            "sha256": version_meta["sha256"],
            "version": version_meta,
        }
        # 当前工作版本对应的变更记录（之后若撤销会被替换为 undone 记录）
        entry["effectiveChangeRecord"] = record
        entry.setdefault("fixHistory", []).append({
            "action": "apply",
            "transactionId": record.get("transaction_id"),
            "selected": record.get("selectedCount", 0),
            "at": record.get("generatedAt"),
            "versionId": version_meta["versionId"],
        })
    skipped = max(0, len([a for a in plan.get("actions") or [] if a.get("kind") == "auto"]) - int(record.get("selectedCount") or 0))
    return {
        "transactionId": record.get("transaction_id"),
        "applied": record.get("selectedCount", 0),
        "skipped": skipped,
        "record": record,
        "csv": csv_text,
        "versionId": version_meta["versionId"],
        "workingVersion": version_meta,
    }


def _undo_context(data: Optional[Dict[str, Any]]) -> Tuple[List[BomItem], Dict[str, Any]]:
    """从请求或当前会话解析撤销所需的（当前 BOM items，修改记录）。"""
    data = data or {}
    record = data.get("record")
    if not isinstance(record, dict):
        with _LOCK:
            lf = (_current().get("lastFix") or {})
            record = lf.get("record")
        if not isinstance(record, dict):
            raise ValueError("没有可撤销的修复记录：请先执行修复，或在请求里提供 record")
    bom_text = str(data.get("bomText") or "")
    if bom_text.strip():
        # 修订 BOM 文本可能已被人工改过：重新解析再逐项检测冲突
        # 前端 File.text() 读到的 bomText 自带 \ufeff；统一用 utf-8 落盘，避免双 BOM。
        tmp = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="")
        try:
            tmp.write(bom_text)
            tmp.close()
            items = load_bom(tmp.name)
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
        return items, record
    with _LOCK:
        lf = (_current().get("lastFix") or {})
        items = list(lf.get("items") or [])
    if not items:
        raise ValueError("请提供修订后的 BOM 文本（bomText），或先通过 /api/fix/apply 生成修订结果")
    return items, record


def fix_undo_preview(data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """预览撤销影响：哪些可安全恢复、哪些已恢复、哪些与人工修改冲突。"""
    items, record = _undo_context(data)
    return undo_preview(items, record)


def fix_undo(data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """执行安全撤销并返回恢复后的 BOM CSV（冲突项保留现值，绝不覆盖人工修改）。"""
    items, record = _undo_context(data)
    result = undo_fix_items(items, record)
    csv_text = _items_to_csv(result["items"])
    summary = {k: v for k, v in result.items() if k != "items"}
    summary["csv"] = csv_text
    with _LOCK:
        entry = _current_ref()
        old_record = (entry.get("lastFix") or {}).get("record") if isinstance((entry.get("lastFix") or {}).get("record"), dict) else None
        if old_record is None and isinstance(record, dict):
            old_record = record
        version_meta = _set_working_version(
            entry, result["items"], csv_text, "undo",
            source=str(entry.get("name") or ""), record=old_record,
        )
        # v0.6.7 复核修复：撤销后生成当前版本对应的 undone 记录，
        # 避免交付包继续附带“已应用”的旧修复记录；冲突项保留 conflict 状态。
        undo_record = None
        if isinstance(old_record, dict):
            undo_record = copy.deepcopy(old_record)
            now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            details_by_id = {
                str(d.get("change_id") or ""): d for d in (result.get("details") or [])
                if isinstance(d, dict) and d.get("change_id")
            }
            kept_auto: List[Dict[str, Any]] = []
            for ch in undo_record.get("changes") or []:
                if not isinstance(ch, dict):
                    continue
                if ch.get("selected") is False or ch.get("apply_status") == "skipped":
                    continue
                cid = str(ch.get("change_id") or ch.get("changeId") or "")
                detail = details_by_id.get(cid, {})
                st = str(detail.get("status") or "")
                if st == "conflict":
                    ch["apply_status"] = "conflict"
                    ch["undo_status"] = "conflict"
                else:
                    ch["apply_status"] = "undone"
                    ch["undo_status"] = st or "restored"
            for af in undo_record.get("autoFixes") or []:
                if not isinstance(af, dict):
                    continue
                cid = str(af.get("changeId") or af.get("change_id") or "")
                detail = details_by_id.get(cid, {})
                if detail.get("status") == "conflict":
                    kept = dict(af)
                    kept["apply_status"] = "conflict"
                    kept["undo_status"] = "conflict"
                    kept_auto.append(kept)
            conflict_count = int(result.get("conflictCount") or 0)
            undo_record["autoFixes"] = kept_auto
            undo_record["selectedCount"] = len(kept_auto)
            undo_record["status"] = "reverted_with_conflict" if conflict_count else "undone"
            undo_record["generatedAt"] = now_text
            undo_record["result_hash"] = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
            undo_tx = "TX-UNDO-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid4().hex[:6].upper()
            undo_record["undoTransactionId"] = undo_tx
            undo_record["undo"] = {
                "transactionId": undo_tx,
                "at": now_text,
                "restored": int(result.get("restored") or 0),
                "alreadyRestored": int(result.get("alreadyRestored") or 0),
                "conflictCount": conflict_count,
                "conflicts": list(result.get("conflicts") or []),
                "note": "已按修改记录撤销当前 BOM；冲突项因存在后续人工修改而保留现值。",
            }
            undo_record["note"] = (
                "本记录为修复撤销后的当前版本变更记录：可安全恢复项已标记 undone，"
                "与人工修改冲突的项标记 conflict 并保留现值。" + " " + str(old_record.get("note") or "")
            )
        entry["effectiveChangeRecord"] = undo_record
        summary["versionId"] = version_meta["versionId"]
        summary["workingVersion"] = version_meta
        summary["effectiveChangeRecord"] = undo_record
        entry["lastUndo"] = summary
        entry.setdefault("fixHistory", []).append({
            "action": "undo",
            "restored": result.get("restored", 0),
            "conflicts": result.get("conflictCount", 0),
            "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "versionId": version_meta["versionId"],
        })
    return summary


def fix_history() -> Dict[str, Any]:
    """查询当前会话的修复/撤销历史与最近一次记录。"""
    with _LOCK:
        entry = _current()
        return {
            "source": entry.get("name") or "",
            "items": list(entry.get("fixHistory") or []),
            "lastFix": (entry.get("lastFix") or {}).get("record"),
            "lastUndo": entry.get("lastUndo"),
        }


FEEDBACK_DECISIONS = ("confirmed_defect", "false_positive", "accepted_exception", "later")


def feedback_export() -> Dict[str, Any]:
    """导出当前会话的人工问题反馈记录（可沉淀为 Benchmark 回归案例）。"""
    with _LOCK:
        entry = _current()
        source = entry.get("name") or ""
        items = sorted((entry.get("feedback") or {}).values(), key=lambda x: x.get("updatedAt") or "")
    return {
        "schema": 1,
        "source": source,
        "ruleVersion": RULESET_VERSION,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "projectScope": "local",
        "total": len(items),
        "items": items,
    }


def record_feedback(data: Dict[str, Any]) -> Dict[str, Any]:
    """记录或更新一条问题反馈；findingId 必须属于当前审计问题清单。"""
    fid = str((data or {}).get("findingId") or "").strip()
    decision = str((data or {}).get("decision") or "").strip()
    comment = str((data or {}).get("comment") or "").strip()[:500]
    if decision not in FEEDBACK_DECISIONS:
        raise ValueError(f"decision 必须是 {', '.join(FEEDBACK_DECISIONS)} 之一")
    with _LOCK:
        entry = _current_ref()
        payload = entry.get("payload") or {}
        issues = list(payload.get("issues") or [])
        if not issues:
            raise ValueError("还没有审计结果，请先审计一次 BOM")
        issue = next((it for it in issues if it.get("findingId") == fid), None)
        if issue is None:
            raise ValueError("找不到对应问题（findingId 不属于当前审计结果）")
        record = {
            "finding_id": fid,
            "decision": decision,
            "rule_id": issue.get("rule") or "",
            "rule_title": issue.get("ruleTitle") or "",
            "message": issue.get("message") or "",
            "designators": list(issue.get("designators") or []),
            "row": issue.get("row") or 0,
            "comment": comment,
            "rule_version": RULESET_VERSION,
            "project_scope": "local",
            "source": entry.get("name") or "",
            "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        entry.setdefault("feedback", {})[fid] = record
        return record


def rule_packs_catalog() -> Dict[str, Any]:
    from .rulepack import builtin_packs

    packs = [{"name": "", "label": "默认规则（25 条离线 + 8 条供应链）", "rules": []}]
    for name, pack in builtin_packs().items():
        packs.append({
            "name": name,
            "label": str(pack.get("label") or name),
            "rules": [{"id": r.get("id"), "title": r.get("title"), "level": r.get("level")} for r in pack.get("rules") or []],
        })
    return {"packs": packs}


def rerun_rule_pack(spec: Any) -> Dict[str, Any]:
    """切换/关闭规则包并用原 BOM 重算；不改变默认 25 条规则的结论。"""
    # 支持名称/路径/JSON 文本，也支持页面直接上传的规则包对象
    text_spec: Any = spec if isinstance(spec, dict) else str(spec or "").strip()
    load_rule_pack(text_spec)  # 提前校验，格式错误给 400 可读原因
    with _LOCK:
        text = _current().get("text") or ""
        name = _current().get("name") or ""
        payload = _current().get("payload") or {}
        lcsc = bool(_current().get("lcsc"))
    if not text:
        raise ValueError("这次审计没有留下 BOM 原文（例如读的是 XLSX），请重新上传/读取一次")
    mode = (payload.get("ai") or {}).get("mode") or ai_adapter.MODE_OFFLINE
    return audit_text(text, name, mode, lcsc=lcsc, rule_pack=text_spec)


def answer_question(question: str, use_ai: bool = False) -> Dict[str, Any]:
    """对当前审计结果做自然语言问答：默认本地规则回答，可选 AI 润色。"""
    from .ask import local_answer, maybe_ai_answer

    q = str(question or "").strip()
    if not q:
        raise ValueError("问题不能为空")
    with _LOCK:
        items = list(_current().get("items") or [])
        issues = list(_current().get("issues") or [])
        payload = dict(_current().get("payload") or {})
    if not items:
        raise ValueError("还没有审计结果，请先审计一次 BOM")
    order = payload.get("order") or {}
    local = local_answer(q, items, issues, order)
    return maybe_ai_answer(q, local, payload, use_ai=bool(use_ai))


def apply_pasted_reply(text: str) -> Dict[str, Any]:
    """把用户贴回来的模型回复解析成八列表，挂到当前会话结果上。

    解析不到表格就明确报错，不要用一段空表和稀泥——用户会以为模型没给结论。
    """
    rows = ai_adapter.parse_audit_table(text)
    if not rows:
        raise ValueError("没在这段文本里找到八列表格，请确认贴回的是模型回复的正文（含表头）")
    with _LOCK:
        payload = _current().get("payload")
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
        key = _session_key(_current().get("name") or "")
        _SESSIONS.setdefault(key, {}).update({"payload": payload})
    return payload


def run_web_ai() -> Dict[str, Any]:
    """模式②：点一次直接生成 AI 审计表（自动选择最顺手的引擎）。

    - 本机已经配置 API Key（.env 或「设置 Key」）：直接调用模型最快最稳，
      问题少一次请求，问题多自动分批，按实际用量估算几分钱；
    - 没有 API Key：自动驱动本机浏览器里的 DeepSeek 网页版（0 元），
      首次需要在弹出的窗口登录一次，登录态保存在本机 profile，之后全自动。
    不再让用户手动复制提示词、也不用把回复粘回来。
    """
    with _LOCK:
        items = list(_current().get("items") or [])
        issues = list(_current().get("issues") or [])
        name = _current().get("name") or ""
        key = _CURRENT.get("key", "")
    if not items:
        raise ValueError("还没有审计结果，请先导入 BOM 或从 EDA 读取当前工程")
    if not issues:
        raise ValueError("本地规则没有发现问题，不需要再做 AI 复核")

    prompt = ai_adapter.build_prompt_pack(issues, name, items)
    started = time.time()
    providers = ai_adapter._providers()
    if providers:
        if len(issues) <= 35:
            result = ai_adapter.summarize_issues(issues, name, items)
        else:
            result = ai_adapter.summarize_batched(
                issues, name, items,
                progress=lambda done, total: print(f"[easybom] AI 一键分析进度 {done}/{total} 批", flush=True),
            )
        if not result.available:
            raise ValueError((result.error or "模型调用失败") + "；请检查「设置 Key」或稍后重试")
        summary = result.summary or ""
        rows = ai_adapter.parse_audit_table(summary)
        if not rows:
            raise ValueError("模型回复里没找到八列表格，请重试一次，或改用 ③ 自带 Key 联网")
        cost = ai_adapter.estimate_cost(len(prompt), len(summary))
        elapsed = round(time.time() - started, 1)
        ai_update = {
            "available": True,
            "provider": result.provider + "（一键分析）",
            "summary": summary.strip(),
            "rows": rows,
            "prompt": "",
            "cost": cost,
            "elapsed": elapsed,
            "note": result.note or (
                f"已用本机配置的 API Key 直接生成并解析 {len(rows)} 行，"
                f"估算约 ¥{cost.get('yuan', 0)}（以厂商账单为准）。"
            ),
        }
    else:
        from . import ai_web

        result = ai_web.analyze_with_deepseek_web(
            prompt,
            progress=lambda message: print(f"[easybom] {message}", flush=True),
        )
        rows = result.get("rows") or ai_adapter.parse_audit_table(result.get("text") or "")
        if not rows:
            raise ValueError("DeepSeek 回复里没找到八列表格，请重试一次")
        ai_update = {
            "available": True,
            "provider": "DeepSeek 网页版（一键分析）",
            "summary": (result.get("text") or "").strip(),
            "rows": rows,
            "prompt": "",
            "cost": {"tokensIn": 0, "tokensOut": 0, "yuan": 0.0,
                     "baseline": "DeepSeek 网页版对话，本机不产生 API 费用"},
            "elapsed": result.get("elapsed", 0.0),
            "note": f"已自动从 DeepSeek 网页版取回并解析 {len(rows)} 行；登录态与结果只保存在本机。",
        }

    with _LOCK:
        current = _current()
        if key and _CURRENT.get("key") != key:
            raise ValueError("AI 分析期间切换了工程，结果未写回，请重新点一次「AI 分析」")
        if not current.get("payload"):
            raise ValueError("还没有审计结果，请先审计一次 BOM")
        payload = json.loads(json.dumps(current["payload"]))
        payload["ai"] = {
            **(payload.get("ai") or {}),
            **ai_update,
            "mode": ai_adapter.MODE_PASTE,
            "modeLabel": ai_adapter.MODE_LABEL[ai_adapter.MODE_PASTE],
            "autoEngine": "api" if providers else "web",
        }
        payload["generatedAt"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _SESSIONS.setdefault(_session_key(current.get("name") or ""), {}).update({"payload": payload})
    return payload


def render_page() -> str:
    from .eda_basis import basis_json
    return (PAGE_HTML.replace("__VERSION__", __version__)
            .replace("__RULESET__", ruleset_info())
            .replace("__EDA_SNAPSHOT_BASIS__", basis_json()))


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
            "Access-Control-Allow-Headers": "Content-Type, X-EasyBOM-Audit-Id",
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
        print(f"[easybom] {self.address_string()} {fmt % args} origin={self.headers.get('Origin')!r}", flush=True)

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

    def _download(self, code: int, body: bytes, content_type: str, filename: str) -> None:
        """下载响应：附带 Content-Disposition，供浏览器另存交付 ZIP。"""
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("X-EasyBOM-Filename", filename)
        self.send_header("Content-Length", str(len(body)))
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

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
        _REQ.audit_id = self.headers.get("X-EasyBOM-Audit-Id", "")
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            self._send(200, render_page().encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            port = self.server.server_address[1] if getattr(self, "server", None) else 0
            info = build_info()
            self._json(200, {
                "ok": True,
                "application": "EasyBOM",
                "status": "ok",
                "product": info["product"],
                "version": __version__,
                "targetVersion": info["targetVersion"],
                "displayVersion": info["displayVersion"],
                "buildType": info["buildType"],
                "gitCommit": info["gitCommit"],
                "api_version": 1,
                "apiVersion": 1,
                "snapshotSchemaVersion": info["snapshotSchemaVersion"],
                "port": port,
                "ruleset": ruleset_info(),
                "modes": list(ai_adapter.MODES),
                "capabilities": {
                    "audit": True,
                    "cpl_check": True,
                    "fix_preview": True,
                    "undo": True,
                    "benchmark": True,
                    "doctor": True,
                    "verify": True,
                    "project_sync": True,
                    "instance_index": True,
                    "quick_recheck": True,
                    "consistency": True,
                    "consistency_rules": len(CONSISTENCY_RULES),
                    "preflight": True,
                    "preflight_profiles": len(PREFLIGHT_PROFILES),
                    "package": True,
                    "package_modes": 2,
                    "cplSnapshotValidation": True,
                    "productionEligibility": True,
                    "activeCplBinding": True,
                    "deliveryTasks": ["smt_assembly", "bom_procurement", "manual_assembly"],
                },
            })
            return
        if path == "/api/latest":
            payload = latest_payload()
            if not payload:
                self._json(404, {"error": "还没有审计结果"})
                return
            self._json(200, payload)
            return
        if path == "/api/verification/latest":
            result = latest_verification()
            if not result:
                self._json(404, {"error": "还没有参数核对结果"})
                return
            self._json(200, result)
            return
        if path == "/api/consistency/latest":
            result = latest_consistency()
            if not result:
                self._json(404, {"error": "还没有多源一致性检查结果"})
                return
            self._json(200, {"ok": True, "consistency": result})
            return
        if path == "/api/preflight/latest":
            result = latest_preflight()
            if not result:
                self._json(404, {"error": "还没有打样前检查结果"})
                return
            self._json(200, {"ok": True, "preflight": result})
            return
        if path in ("/api/project/instances", "/api/project/state", "/api/issue-statuses"):
            state = get_project_state()
            if not state.get("auditId"):
                self._json(404, {"error": "还没有审计结果"})
                return
            self._json(200, state)
            return
        if path.startswith("/api/verifications/"):
            # v0.6.1：按 verificationId 取回整次结果或指定证据，避免仅凭 EV 编号跨任务串证据
            rest = path[len("/api/verifications/"):].strip("/")
            parts = rest.split("/")
            vid = parts[0] if parts else ""
            result = get_verification(vid)
            if not result:
                self._json(404, {"error": "未找到该核对记录，可能已过期"})
                return
            if len(parts) == 1:
                self._json(200, result)
                return
            if len(parts) == 3 and parts[1] == "evidence":
                ev = find_verification_evidence(parts[2], verification_id=vid)
                if not ev:
                    self._json(404, {"error": "该核对记录中未找到此证据编号"})
                    return
                self._json(200, ev)
                return
            self._json(404, {"error": "接口路径不存在"})
            return
        if path == "/api/catalog/template":
            fmt = (query.get("format") or ["xlsx"])[0].lower()
            if fmt not in {"xlsx", "csv"}:
                self._json(400, {"error": "模板格式仅支持 xlsx 或 csv"})
                return
            from .catalog import write_catalog_template

            filename = f"EasyBOM_参数目录模板.{fmt}"
            with tempfile.TemporaryDirectory() as td:
                tmp = write_catalog_template(Path(td) / filename)
                data = tmp.read_bytes()
            saved = save_download_bytes(filename, data)
            self._json(200, {"path": saved, "filename": filename, "format": fmt, "size": len(data)})
            return
        if path.startswith("/api/evidence/"):
            vid = (query.get("verificationId") or [""])[0]
            evidence = find_verification_evidence(
                path[len("/api/evidence/"):],
                verification_id=vid,
                audit_scope=_verification_scope(),
            )
            if not evidence:
                self._json(404, {"error": "未找到该证据编号，可能核对结果已过期"})
                return
            self._json(200, evidence)
            return
        if path == "/api/order-url":
            self._json(200, {"url": get_order_url()})
            return
        if path == "/api/order-plan":
            boards = (query.get("boards") or ["1"])[0]
            self._json(200, current_order_plan(boards))
            return
        if path == "/api/export/bom.csv":
            boards = (query.get("boards") or ["1"])[0]
            csv_text = order_bom_csv(boards)
            if not csv_text:
                self._json(404, {"error": "还没有审计结果，无法导出下单 BOM"})
                return
            self._send(200, csv_text.encode("utf-8"), "text/csv; charset=utf-8")
            return
        if path == "/api/config":
            self._json(200, config_payload())
            return
        if path == "/api/rules":
            self._json(200, rules_catalog())
            return
        if path == "/api/rule-packs":
            self._json(200, rule_packs_catalog())
            return
        if path == "/api/fix-plan":
            try:
                self._json(200, current_fix_plan())
            except ValueError as exc:
                self._error(400, str(exc))
            return
        if path == "/api/export/fixed.csv":
            try:
                changes = _change_id_list((query.get("changes") or [None])[0])
                csv_text = current_fixed_bom_csv(changes)
            except ValueError as exc:
                self._error(404, str(exc))
                return
            self._send(200, csv_text.encode("utf-8"), "text/csv; charset=utf-8")
            return
        if path == "/api/export/fix-record.json":
            try:
                changes = _change_id_list((query.get("changes") or [None])[0])
                self._json(200, current_fix_record(changes))
            except ValueError as exc:
                self._error(404, str(exc))
            return
        if path == "/api/fix/history":
            self._json(200, fix_history())
            return
        if path == "/api/feedback":
            self._json(200, feedback_export())
            return
        if path == "/api/diff":
            try:
                self._json(200, diff_last_two())
            except ValueError as exc:   # 只审过一次：让页面拿到可读的原因，而不是断开连接
                self._error(400, str(exc))
            return
        self._error(404, "未知路径：" + path)

    def do_POST(self) -> None:  # noqa: N802
        _REQ.audit_id = self.headers.get("X-EasyBOM-Audit-Id", "")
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
                ctx = req.get("context") if isinstance(req.get("context"), dict) else None
                payload = audit_text(
                    text,
                    req.get("name") or "粘贴的BOM",
                    req.get("mode") if req.get("mode") is not None else bool(req.get("useAi")),
                    lcsc=_truthy(req.get("lcsc")),
                    rule_pack=str(req.get("rulePack") or ""),
                    context=ctx,
                )
                self._json(200, payload)
                return

            if parsed.path == "/api/audit-file":
                name = unquote((query.get("name") or ["upload.csv"])[0])
                raw_mode = (query.get("mode") or [""])[0]
                if not raw_mode:
                    raw_mode = (query.get("ai") or ["0"])[0] in ("1", "true", "yes")
                lcsc = _truthy((query.get("lcsc") or ["0"])[0])
                rule_pack = (query.get("rulePack") or [""])[0]
                data = self._read_body()
                if not data:
                    self._error(400, "文件内容为空")
                    return
                payload = audit_bytes(data, name, raw_mode, lcsc=lcsc, rule_pack=rule_pack)
                self._json(200, payload)
                return

            if parsed.path == "/api/project/snapshot":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                self._json(200, sync_project_snapshot(req))
                return

            if parsed.path == "/api/project/recheck":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}") if body else {}
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                self._json(200, recheck_project(req))
                return

            if parsed.path == "/api/issue-status":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                self._json(200, set_issue_status(req))
                return

            if parsed.path == "/api/catalog/import":
                # v0.6.1：上传 CSV/XLSX/JSON 参数目录，返回标准化 JSON 与导入报告（不持久化）
                from .catalog import catalog_payload_from_bytes

                name = unquote((query.get("name") or ["catalog.csv"])[0])
                data = self._read_body()
                if not data:
                    self._error(400, "参数目录文件内容为空")
                    return
                try:
                    payload = catalog_payload_from_bytes(data, name)
                except (ValueError, OSError, json.JSONDecodeError) as exc:
                    self._error(400, f"参数目录导入失败：{exc}")
                    return
                self._json(200, payload)
                return

            if parsed.path == "/api/verify":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                try:
                    result = run_parameter_verification(req)
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
                self._json(200, result)
                return

            if parsed.path == "/api/consistency":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                try:
                    result = run_consistency_check(req)
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
                except Exception as exc:
                    self._error(400, f"多源一致性检查失败：{exc}")
                    return
                self._json(200, {"ok": True, **result, "markdown": consistency_markdown(result)})
                return

            if parsed.path == "/api/preflight":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}")
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                try:
                    result = run_preflight_check(req)
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
                except Exception as exc:
                    self._error(400, f"打样前检查失败：{exc}")
                    return
                self._json(200, {"ok": True, **result, "markdown": preflight_markdown(result)})
                return

            if parsed.path == "/api/package":
                body = self._read_body()
                try:
                    req = json.loads(body.decode("utf-8") or "{}") if body else {}
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._error(400, f"请求体不是合法 JSON：{exc}")
                    return
                if not isinstance(req, dict):
                    self._error(400, "请求体应为 JSON 对象")
                    return
                try:
                    data, manifest, filename = run_package_request(req)
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
                except Exception as exc:
                    self._error(400, f"生成交付包失败：{exc}")
                    return
                # 供测试/调试读取的摘要响应头（不含内部数据）
                self._download(200, data, "application/zip", filename)
                return

            if parsed.path == "/api/cpl-check":
                # BOM 使用当前会话最近一次审计的物料；坐标文件是本次上传的原始字节。
                name = unquote((query.get("name") or ["cpl.csv"])[0])
                data = self._read_body()
                # v0.6.7 第六轮：新文件一到达就先清掉旧活动 CPL 与旧预检/一致性缓存。
                # 后续无论解析失败、空文件还是格式不支持，都不能让旧 CPL 的 PASS 状态继续生效。
                with _LOCK:
                    entry = _active_entry()
                    _clear_active_cpl_state(entry)
                    items = list((entry or {}).get("items") or [])
                    bom_name = (entry or {}).get("name") or ""
                    # 任务 01：/api/cpl-check 也取当前会话的工程快照，走同一套快照↔CPL 核心比对
                    session_snapshot = (entry or {}).get("projectSnapshot")
                    captured_version_id = str(((entry or {}).get("workingVersion") or {}).get("versionId") or "")
                if not data:
                    self._json(400, {"error": "坐标文件内容为空", "cplCleared": True,
                                     "activeCpl": {}, "cplFileName": name})
                    return
                if not items:
                    self._json(400, {"error": "还没有审计结果，请先导入并审计 BOM，再上传坐标文件",
                                     "cplCleared": True, "activeCpl": {}, "cplFileName": name})
                    return
                suffix = Path(name).suffix.lower()
                if suffix not in _ALLOWED_SUFFIX:
                    self._json(400, {
                        "error": f"不支持的坐标文件格式：{suffix or '（无扩展名）'}；"
                                 "请使用 CSV / XLSX / XLS / TXT / TSV",
                        "cplCleared": True, "activeCpl": {}, "cplFileName": name,
                    })
                    return
                from .cpl import (
                    COORDINATE_MISMATCH_SUGGESTION,
                    check_bom_cpl,
                    classify_bom_item,
                    compare_cpl_to_pcb,
                    cpl_result_to_dict,
                    parse_cpl,
                    snapshot_validation_summary,
                )

                try:
                    with tempfile.TemporaryDirectory(prefix="easybom-cpl-") as tmp:
                        cpl_path = Path(tmp) / ("upload" + suffix)
                        cpl_path.write_bytes(data)
                        parsed_cpl = parse_cpl(cpl_path, source_name=name)
                    result = check_bom_cpl(items, parsed_cpl)
                    boards = (
                        normalize_snapshot(session_snapshot).get("boards") or []
                        if isinstance(session_snapshot, dict) else []
                    )
                    non_smt_refs = {
                        str(ref).upper()
                        for it in items if classify_bom_item(it) != "smt"
                        for ref in (it.designators or [])
                    }
                    cpl_snapshot_validation = compare_cpl_to_pcb(
                        boards, parsed_cpl, excluded_designators=non_smt_refs
                    )
                    added = 0
                    if cpl_snapshot_validation.get("status") == "FAILED":
                        for it in cpl_snapshot_validation.get("issues") or []:
                            if it.get("severity") != "error":
                                continue
                            code = it.get("code") or ""
                            # 非法坐标/重复位号/CPL 多余位号由 check_bom_cpl 既有规则报告，避免重复
                            if code in {"invalid_cpl_coordinate", "duplicate_cpl_designator", "cpl_only_designators"}:
                                continue
                            rule_name = (
                                "pcb_cpl_side_mismatch" if code == "layer_mismatch"
                                else "pcb_cpl_coordinate_mismatch"
                            )
                            ev = it.get("evidence") or {}
                            row_no = int((ev.get("cpl") or {}).get("row") or ev.get("cplRow") or 0)
                            result["issues"].append(AuditIssue(
                                level="Error",
                                rule=rule_name,
                                designators=[it.get("designator")] if it.get("designator") else [],
                                message=it.get("message") or "",
                                suggestion=COORDINATE_MISMATCH_SUGGESTION,
                                row_number=row_no,
                            ))
                            added += 1
                    if added:
                        result["counts"] = summarize_issues(result["issues"])
                        result["ok"] = int(result["counts"].get("Error") or 0) == 0
                    result_json = cpl_result_to_dict(result, bom_name, name)
                    summary = snapshot_validation_summary(cpl_snapshot_validation)
                    # 独立字段完整保留状态/匹配数/不一致数/issues/unit/tolerance/reason
                    result_json["cplSnapshotValidation"] = summary
                    # P1-02：拆分文件/BOM-CPL/快照坐标/生产资格语义，避免 ok 混为一谈
                    result_json["fileValidation"] = {
                        "ok": not bool(result_json.get("errors")),
                        "errors": list(result_json.get("errors") or []),
                        "counts": dict(result_json.get("counts") or {}),
                    }
                    result_json["bomCplValidation"] = {
                        "ok": bool(result_json.get("ok")),
                        "counts": dict(result_json.get("counts") or {}),
                        "matched": result_json.get("matched"),
                        "missing": result_json.get("missing"),
                        "extra": result_json.get("extra"),
                    }
                    from .production_policy import evaluate_production_eligibility
                    pseudo_pf = {"status": "PASS", "profile": "smt", "deliveryTask": "smt_assembly"}
                    coord_elig = evaluate_production_eligibility(
                        preflight=pseudo_pf, snapshot_validation=summary,
                        cpl_present=True, cpl_validation_ok=bool(result_json.get("ok")),
                    )
                    result_json["productionEligible"] = bool(coord_elig.get("eligible"))
                    result_json["productionEligibility"] = coord_elig
                    result_json["blockingReasons"] = list(coord_elig.get("blockingReasons") or [])
                    # P0-03：登记为当前会话唯一活动 CPL（绑定 auditId/项目/工作版本/快照/CPL 哈希）
                    with _LOCK:
                        if entry is not None and _active_entry() is entry and \
                                str((entry.get("workingVersion") or {}).get("versionId") or "") == captured_version_id:
                            ac = _store_active_cpl(
                                entry, data=data, name=name, parsed_cpl=parsed_cpl,
                                snapshot=session_snapshot or {},
                                result_json=result_json, snapshot_validation=summary,
                            )
                            result_json["activeCpl"] = _active_cpl_public(entry)
                        else:
                            result_json["activeCpl"] = {}
                        result_json.setdefault("cplCleared", False)
                        result_json.setdefault("cplFileName", name)
                except ValueError as exc:
                    self._json(400, {"error": str(exc), "cplCleared": True,
                                     "activeCpl": {}, "cplFileName": name})
                    return
                except Exception as exc:
                    self._json(400, {"error": f"坐标文件解析失败：{exc}", "cplCleared": True,
                                     "activeCpl": {}, "cplFileName": name})
                    return
                self._json(200, result_json)
                return

            if parsed.path == "/api/cpl-clear":
                # P0-03：显式清空当前会话活动 CPL，旧预检/一致性结果同步失效，不能残留旧通过状态
                self._read_body()
                with _LOCK:
                    entry = _active_entry()
                    _clear_active_cpl_state(entry)
                    result = {"ok": True, "cplCleared": True, "activeCpl": {}}
                self._json(200, result)
                return

            if parsed.path == "/api/supply":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, rerun_supply(_truthy(req.get("enabled"))))
                return

            if parsed.path == "/api/mode":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, rerun_mode(req.get("mode")))
                return

            if parsed.path == "/api/ai/web":
                self._read_body()
                from .ai_web import WebAIError

                try:
                    payload = run_web_ai()
                except WebAIError as exc:
                    # 408：首次登录超时，页面提示用户再点一次；502：浏览器/页面结构问题
                    self._json(408 if exc.need_login else 502,
                               {"error": str(exc), "need_login": exc.need_login})
                    return
                self._json(200, payload)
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
                if req.get("base64"):
                    try:
                        data = base64.b64decode(str(req.get("base64")))
                    except Exception as exc:
                        self._error(400, f"文件内容解码失败：{exc}")
                        return
                    path = save_download_bytes(str(req.get("name") or "download.bin"), data)
                else:
                    path = save_download(str(req.get("name") or ""), str(req.get("text") or ""))
                self._json(200, {"path": path})
                return

            if parsed.path == "/api/config":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, save_config(req))
                return

            if parsed.path == "/api/rules":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                userconfig.update_rules(req.get("disabled"))
                payload = rerun_rules()  # 规则变了立刻用原 BOM 重算，页面不用再拖一次文件
                self._json(200, {"rules": rules_catalog(), "audit": payload})
                return

            if parsed.path == "/api/rule-pack":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, rerun_rule_pack(req.get("name") or req.get("pack") or ""))
                return

            if parsed.path == "/api/ask":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, answer_question(str(req.get("question") or ""), _truthy(req.get("useAi"))))
                return

            if parsed.path == "/api/fix/preview":
                self._json(200, fix_preview())
                return

            if parsed.path == "/api/fix/apply":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                changes = req.get("changeIds") if "changeIds" in req else req.get("changes")
                self._json(200, apply_fix(changes))
                return

            if parsed.path == "/api/fix/undo-preview":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}") if body else {}
                self._json(200, fix_undo_preview(req))
                return

            if parsed.path == "/api/fix/undo":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}") if body else {}
                self._json(200, fix_undo(req))
                return

            if parsed.path == "/api/feedback":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                self._json(200, record_feedback(req))
                return

            if parsed.path == "/api/report":
                body = self._read_body()
                req = json.loads(body.decode("utf-8") or "{}")
                path = build_report(str(req.get("format") or "html"))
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


def _port_in_use(host: str, port: int) -> bool:
    """端口是不是已经有人在监听。

    Windows 上 SO_REUSEADDR 允许两个进程绑同一个端口（后绑的会把流量抢走），
    所以光靠 bind 抛不抛错判断不可靠，先真的连一下。
    """
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def bind_server(host: str = "127.0.0.1", port: int = 8787, tries: int = 5) -> ThreadingHTTPServer:
    """从 port 起往后试 tries 个端口，返回第一个真正能用的服务实例。

    用户装扩展后点菜单，看到的只有「打开成功」或「连不上」；端口被占时自动换一个
    并打印出来，比让他自己查是哪个程序占了 8787 更省事。
    """
    for candidate in range(port, port + tries):
        if _port_in_use(host, candidate):
            print(f"端口 {candidate} 被占用，换下一个…", flush=True)
            continue
        try:
            return make_server(host, candidate)
        except OSError as exc:
            print(f"端口 {candidate} 起不来（{exc}），换下一个…", flush=True)
    raise SystemExit(f"{port}-{port + tries - 1} 都被占用，请先关掉占用端口的程序，或用 --port 指定别的端口")


def serve(host: str = "127.0.0.1", port: int = 8787, open_browser: bool = True) -> None:
    """阻塞式启动服务；Ctrl+C 结束。端口被占时自动往后找。"""
    httpd = bind_server(host, port)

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
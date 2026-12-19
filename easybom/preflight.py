"""v0.6.4 打样前一键检查（preflight）与交付状态体系。

把 BOM 结构审计、数量检查、采购参数核对、多源一致性、供应链核对与
成本估算汇总为一次“打样前检查”，统一输出 PASS / REVIEW / BLOCKED /
INCOMPLETE 四种状态，并按交付场景模板决定哪些检查是必需的。

设计约束：
- 缺失的数据源/未执行的检查不会当作通过；
- 状态采用“多状态并存”，例如既有阻塞问题又缺少必需数据时同时列出；
- 所有结论只覆盖当前配置范围，不输出“可以安全投产”这类越界结论。
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
import html as _html
import json

from .consistency import (
    check_consistency,
    check_consistency_files,
    consistency_markdown,
)
from .model import BomItem
from .rules import AuditIssue, audit_items, summarize_issues

PREFLIGHT_VERSION = "1.1"

# 交付场景模板：requiredChecks 决定哪些检查缺席时会把结论降为 INCOMPLETE。
# consistencyProfile 表示该场景调用多源一致性时采用的分级模板。
PREFLIGHT_PROFILES: Dict[str, Dict[str, Any]] = {
    "personal": {
        "label": "个人打样",
        "description": "BOM 完整性、采购料号、数量",
        "requiredChecks": ["bom_audit", "quantity"],
        "consistencyProfile": "personal",
    },
    "smt": {
        "label": "SMT 贴片",
        "description": "BOM、CPL、DNP、封装、数量",
        "requiredChecks": ["bom_audit", "quantity", "consistency"],
        "consistencyProfile": "smt",
    },
    "strict": {
        "label": "工程严格模式",
        "description": "参数真实性、装配版本、供应链",
        "requiredChecks": ["bom_audit", "quantity", "procurement", "consistency", "supply"],
        "consistencyProfile": "strict",
    },
    "batch": {
        "label": "企业批量生产",
        "description": "批准物料、变更记录、库存、豁免、交付完整性",
        "requiredChecks": [
            "bom_audit", "quantity", "procurement", "consistency", "supply", "estimate",
            "approved", "change_record", "waivers", "delivery",
        ],
        "consistencyProfile": "production",
    },
    "offline": {
        "label": "仅离线检查",
        "description": "本地规则、目录文件、CPL（不要求联网供应链）",
        "requiredChecks": ["bom_audit", "quantity"],
        "consistencyProfile": "personal",
    },
}

CHECK_LABELS: Dict[str, str] = {
    "bom_audit": "BOM 结构审计",
    "quantity": "数量与位号检查",
    "procurement": "参数真实性核对",
    "consistency": "多源一致性（BOM / PCB / CPL）",
    "supply": "供应链与库存核对",
    "estimate": "采购数量与成本估算",
    "approved": "批准物料核对",
    "change_record": "变更记录核对",
    "waivers": "豁免记录核对",
    "delivery": "交付完整性检查",
}

_PREFLIGHT_DISCLAIMER = (
    "EasyBOM 可以确认当前配置范围内的 BOM、装配文件和采购核对结果；"
    "电气正确性、PCB 可制造性、热设计等仍需相应的专业验证。"
)


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _issue_to_dict(issue: AuditIssue) -> Dict[str, Any]:
    return {
        "level": issue.level,
        "rule": issue.rule,
        "designators": list(issue.designators or []),
        "message": issue.message,
        "suggestion": issue.suggestion,
        "row": issue.row_number,
    }


def _supply_check(supply: Optional[Dict[str, Any]], required: bool) -> Dict[str, Any]:
    """供应链与库存核对：只读取已调用方提供的供应链结果，不主动联网。"""
    enabled = bool(supply and supply.get("enabled"))
    if not enabled:
        return {
            "key": "supply",
            "label": CHECK_LABELS["supply"],
            "status": "missing" if required else "skipped",
            "required": required,
            "message": "未执行供应链查询（可选联网步骤，遵循当前用户设置）",
            "errorCount": 0,
            "warningCount": 0,
            "issueCount": 0,
            "details": {},
        }
    coverage = supply.get("coverage") if isinstance(supply.get("coverage"), dict) else {}
    total = int(coverage.get("total") or 0)
    checked = int(coverage.get("checked") or 0)
    unchecked = int(coverage.get("unchecked") or 0)
    failed = int(coverage.get("failed") or 0)
    not_found = int(coverage.get("notFound") or 0)
    quota_limited = bool(coverage.get("quotaLimited"))
    details = {
        "source": supply.get("source") or coverage.get("source") or "",
        "status": supply.get("status") or "",
        "coverage": coverage,
    }
    review_reasons: List[str] = []
    if unchecked > 0:
        review_reasons.append(f"{unchecked} 个料号尚未查询")
    if failed > 0:
        review_reasons.append(f"{failed} 个料号查询失败")
    if not_found > 0:
        review_reasons.append(f"{not_found} 个料号查无此料")
    if quota_limited and unchecked > 0:
        review_reasons.append("受查询额度限制")
    if review_reasons:
        status = "review"
        message = "；".join(review_reasons)
    elif total and checked < total:
        status = "review"
        message = f"仅核对 {checked}/{total} 个料号"
    else:
        status = "passed"
        message = _clean(supply.get("status")) or (
            f"供应链已核对 {checked}/{total} 个料号" if total else "供应链核对已完成"
        )
    return {
        "key": "supply",
        "label": CHECK_LABELS["supply"],
        "status": status,
        "required": required,
        "message": message,
        "errorCount": 0,
        "warningCount": len(review_reasons),
        "issueCount": len(review_reasons),
        "details": details,
    }


def _estimate_check(
    items: Sequence[BomItem],
    supply: Optional[Dict[str, Any]],
    required: bool,
    boards: int = 1,
) -> Dict[str, Any]:
    """采购数量与成本估算：只使用供应链结果里已经拿到的参考单价，不编造价格。"""
    quotes = dict((supply or {}).get("quotes") or {}) if isinstance(supply, dict) else {}
    qty_multiplier = max(1, int(boards or 1))
    rows: List[Dict[str, Any]] = []
    priced = 0
    unpriced_parts: List[str] = []
    total = 0.0
    total_units = 0.0
    currency = "CNY"
    for item in items:
        qty = float(item.quantity) if item.quantity is not None else 1.0
        qty = max(0.0, qty) * qty_multiplier
        total_units += qty
        key = ""
        for cand in (item.supplier_pn, item.mpn):
            if cand and cand.strip().upper() in quotes:
                key = cand.strip().upper()
                break
        quote = quotes.get(key) if key else None
        price = None
        if isinstance(quote, dict):
            raw_price = quote.get("price")
            try:
                price = float(raw_price) if raw_price is not None else None
            except (TypeError, ValueError):
                price = None
        line_total = (price * qty) if (price is not None and price >= 0) else None
        if line_total is not None:
            priced += 1
            total += line_total
        else:
            for ref in (item.designators or [item.value or item.mpn or f"行{item.row_number}"]):
                unpriced_parts.append(str(ref))
        rows.append({
            "designators": list(item.designators or []),
            "value": item.value or "",
            "mpn": item.mpn or "",
            "supplierPn": item.supplier_pn or "",
            "quantity": qty,
            "unitPrice": price,
            "lineTotal": round(line_total, 4) if line_total is not None else None,
            "quoteFound": quote is not None,
        })
    if not rows:
        status = "missing" if required else "skipped"
        message = "没有可估算的 BOM 物料"
    elif priced == 0:
        status = "missing" if required else "skipped"
        message = "未取得可用的供应链参考单价，无法估算成本（不编造价格）"
    elif priced < len(rows):
        status = "review"
        message = f"已估算 {priced}/{len(rows)} 行，另有 {len(rows) - priced} 行缺少报价"
    else:
        status = "passed"
        message = f"已按参考单价估算 {priced} 行，共 {total_units:g} 颗"
    return {
        "key": "estimate",
        "label": CHECK_LABELS["estimate"],
        "status": status,
        "required": required,
        "message": message,
        "errorCount": 0,
        "warningCount": len(rows) - priced if priced else 0,
        "issueCount": 0,
        "details": {
            "boards": qty_multiplier,
            "currency": currency,
            "referenceTotal": round(total, 2) if priced else None,
            "pricedRows": priced,
            "totalRows": len(rows),
            "unpricedDesignators": unpriced_parts[:200],
            "rows": rows,
            "note": "参考估算仅基于已取得的供应链报价；未含运费、税费、损耗与阶梯价，以供应商页面为准。",
        },
    }


# ---------------------------------------------------------------------------
# v0.6.6 企业批量生产资料：批准物料 / 变更记录 / 豁免 / 交付完整性
# ---------------------------------------------------------------------------
_APPROVED_REJECT_STATUS = {
    "rejected", "reject", "disabled", "forbidden", "draft", "pending", "not_approved",
    "banned", "blocked", "inactive", "disable",
    "禁用", "驳回", "不批准", "未批准", "停用", "草稿", "待批", "待批准", "禁止",
}
_APPROVED_TRUE_VALUES = {"true", "1", "yes", "y", "on", "approved", "approve", "ok", "pass", "passed",
                          "valid", "active", "enabled", "批准", "已批准", "通过", "允许", "启用", "可用", "合格"}
_APPROVED_FALSE_VALUES = {"false", "0", "no", "n", "off", "rejected", "reject", "disabled", "forbidden",
                           "禁用", "不批准", "未批准", "驳回", "停用", "禁止"}


def _normalize_approval_status(value: Any) -> str:
    """返回 approved / rejected / unknown；bool、0/1 和常见中英文状态均可识别。"""
    if isinstance(value, bool):
        return "approved" if value else "rejected"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value == 1:
            return "approved"
        if value == 0:
            return "rejected"
        return "unknown"
    text = _clean(value).lower().replace(" ", "_")
    if not text:
        return "unknown"
    if text in _APPROVED_TRUE_VALUES:
        return "approved"
    if text in _APPROVED_REJECT_STATUS or text in _APPROVED_FALSE_VALUES:
        return "rejected"
    return "unknown"


def finding_id_for_issue(issue: Any) -> str:
    """与 server.finding_id 使用同一稳定算法，保证豁免记录能跨入口匹配审计问题。"""
    import hashlib

    raw = "|".join([
        str(getattr(issue, "rule", "") or ""),
        ",".join(sorted(str(x).strip().upper() for x in (getattr(issue, "designators", None) or []))),
        str(getattr(issue, "row_number", 0) or 0),
        str(getattr(issue, "message", "") or ""),
    ])
    return "F-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8].upper()


def normalize_approved(raw: Any) -> Optional[Dict[str, Any]]:
    """把多种批准物料清单格式归一为可匹配的料号集合。

    支持：
    - 字符串列表：["C25804", "RC0603-10K"]
    - 对象列表：[{"mpn": "...", "supplier_pn": "...", "status": "approved"}]
    - 字典：{"source": "...", "approved": [...]} 或 {"C25804": true}
    """
    if raw is None:
        return None
    source = ""
    entries: Any = raw
    format_valid = isinstance(raw, (dict, list, tuple, set))
    format_error = ""
    # 顶层显式禁用料号（{"approved": [...], "rejected": [...]} / disabled / blocked）
    explicit_rejected: List[str] = []
    if isinstance(raw, dict):
        source = _clean(raw.get("source") or raw.get("name") or raw.get("catalog") or "")
        for rkey in ("rejected", "disabled", "blocked", "forbidden"):
            rval = raw.get(rkey)
            if isinstance(rval, str) and rval.strip():
                explicit_rejected.append(rval.strip())
            elif isinstance(rval, (list, tuple, set)):
                explicit_rejected.extend(str(x).strip() for x in rval if isinstance(x, str) and x.strip())
        found_container = False
        for key in ("approved", "items", "parts", "materials", "list"):
            if key in raw:
                if isinstance(raw.get(key), (list, dict)):
                    entries = raw.get(key)
                    found_container = True
                    break
                # 字段类型明显错误（例如 approved: "C123"）不得悄悄当成有效清单
                if key == "approved":
                    format_valid = False
                    format_error = "approved 字段必须是列表或对象"
                    entries = []
                    found_container = True
                    break
        if not found_container:
            meta_keys = {"source", "name", "catalog", "note", "version", "updatedAt"}
            entries = [
                {"part": k, "status": v}
                for k, v in raw.items() if k not in meta_keys
            ]
    elif not format_valid:
        format_error = "批准物料清单格式无效，应为列表或对象"
        entries = []
    approved: set[str] = set()
    rejected: set[str] = {v.strip().upper() for v in explicit_rejected if v.strip()}
    unknown_set: set[str] = set()
    unknown_details: List[Dict[str, Any]] = []
    raw_count = 0
    iterable: Iterable[Any]
    if isinstance(entries, dict):
        iterable = [{"part": k, "status": v} for k, v in entries.items()]
    elif isinstance(entries, (list, tuple, set)):
        iterable = list(entries)
    else:
        iterable = []
    for entry in iterable:
        raw_count += 1
        status_kind = "approved"
        values: List[str] = []
        entry_status_text = ""
        if isinstance(entry, str):
            values = [entry]
        elif isinstance(entry, dict):
            # 使用 sentinel 区分“字段缺失”与显式 false/0/空字符串
            missing = object()
            raw_status = missing
            for skey in ("status", "state", "approval"):
                if skey in entry:
                    raw_status = entry.get(skey)
                    break
            if raw_status is not missing:
                entry_status_text = _clean(raw_status)
                status_kind = _normalize_approval_status(raw_status)
            elif "approved" in entry:
                entry_status_text = str(entry.get("approved"))
                status_kind = _normalize_approval_status(entry.get("approved"))
            # 没有 status 字段的旧格式对象按清单成员处理（兼容旧数据）；
            # 显式写了无法识别状态则视为 unknown，绝不默认放行。
            for key in (
                "part", "supplier_pn", "supplierPart", "lcsc", "mpn",
                "manufacturer_part", "料号", "供应商料号", "制造商料号",
            ):
                val = entry.get(key)
                if isinstance(val, str) and val.strip():
                    values.append(val.strip())
        if not values:
            continue
        if status_kind == "unknown":
            for v in values:
                key = v.strip().upper()
                unknown_set.add(key)
                unknown_details.append({"part": v.strip(), "status": entry_status_text})
            continue
        target = rejected if status_kind == "rejected" else approved
        for v in values:
            target.add(v.strip().upper())
    # 同一料号既在批准又在禁用/未知清单时以禁用/未知为准，避免冲突放行
    approved -= rejected
    approved -= unknown_set
    return {
        "enabled": True,
        "source": source,
        "parts": sorted(approved),
        "rejected": sorted(rejected),
        "unknown": sorted(unknown_set),
        "unknownDetails": unknown_details,
        "formatValid": format_valid,
        "formatError": format_error,
        "rawCount": raw_count,
    }


_WAIVER_REVOKED_STATUS = {
    "revoked", "withdrawn", "cancelled", "canceled", "inactive", "disabled",
    "已撤销", "已撤回", "作废", "停用", "取消",
}

# v0.6.7 复核修复：只有明确批准的状态才可生效；未批准/已拒绝/待审批等一律无效。
_WAIVER_APPROVED_STATUS = {
    "approved", "active", "valid", "accepted", "approve", "ok",
    "批准", "已批准", "有效", "生效", "已生效", "通过", "已通过",
}
_WAIVER_NON_APPROVED_STATUS = {
    "rejected", "denied", "declined", "pending", "draft", "expired", "invalid",
    "已拒绝", "拒绝", "待批准", "待审批", "待确认", "草稿", "已过期", "无效",
}
_GLOBAL_SCOPE_VALUES = {"*", "all", "any", "global", "全局"}


def _truthy_waiver_flag(value: Any) -> bool:
    """统一解析布尔/字符串标志；未识别的值按 False 处理，不误放行。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y", "on", "是", "已批准", "approved"}
    return False


def _waiver_expiry_status(raw_value: Any) -> str:
    """校验豁免有效期：返回 ok / expired / invalid。"""
    text = _clean(raw_value)
    if not text:
        return "ok"
    candidate = text.replace("/", "-").strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        # 允许只写日期（fromisoformat 已覆盖绝大多数 YYYY-MM-DD）
        try:
            parsed = datetime.strptime(text[:10], "%Y-%m-%d")
        except ValueError:
            return "invalid"
    if parsed.date() < datetime.now().date():
        return "expired"
    return "ok"


def normalize_waivers(raw: Any, *, context: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Dict[str, Any]]]:
    """把豁免记录归一为 {findingId: {note, approvedBy, valid, invalidReasons, ...}}。

    正式豁免必须同时有说明与批准人，且未过期/未撤销/工程范围匹配；
    任何一项不满足都标记 valid=False，但保留审计记录供留痕查看。
    """
    if raw is None:
        return None
    ctx = context or {}
    ctx_project = _clean(ctx.get("projectId") or ctx.get("project") or ctx.get("project_id") or "")
    ctx_audit = _clean(ctx.get("auditId") or ctx.get("audit_id") or "")
    ctx_scope = _clean(ctx.get("scope") or "")
    records: Dict[str, Dict[str, Any]] = {}
    wrapper_rec: Dict[str, Any] = {}
    items: Any = raw
    if isinstance(raw, dict):
        if isinstance(raw.get("waivers"), (dict, list)):
            # v0.6.7 二次复核修复：保留包装层，用于把 projectId/auditId/scope 继承给子记录，
            # 避免包装格式下工程专属范围被忽略而跨工程生效。
            wrapper_rec = raw
            items = raw["waivers"]
        else:
            items = raw

    def _inherit_wrapper_scope(rec: Dict[str, Any]) -> Dict[str, Any]:
        """子记录未显式声明范围字段时，继承 waivers 包装层的工程/审计/适用范围。"""
        if not wrapper_rec:
            return rec
        merged = dict(rec)
        for canonical, aliases in (
            ("projectId", ("projectId", "project_id", "project", "工程")),
            ("auditId", ("auditId", "audit_id", "audit")),
            ("scope", ("scope", "适用范围")),
        ):
            if any(_clean(merged.get(alias)) for alias in aliases):
                continue
            inherited = next((
                _clean(wrapper_rec.get(alias)) for alias in aliases
                if _clean(wrapper_rec.get(alias))
            ), "")
            if inherited:
                merged[canonical] = inherited
        return merged

    if isinstance(items, list):
        for rec in items:
            if not isinstance(rec, dict):
                continue
            fid = _clean(rec.get("findingId") or rec.get("finding_id") or rec.get("id") or rec.get("issueId"))
            if fid:
                records[fid] = _inherit_wrapper_scope(dict(rec))
    elif isinstance(items, dict):
        for fid, rec in items.items():
            key = _clean(fid)
            if not key:
                continue
            if isinstance(rec, dict):
                normalized = dict(rec)
            elif isinstance(rec, str):
                normalized = {"note": rec}
            else:
                normalized = {}
            normalized.setdefault("findingId", key)
            records[key] = _inherit_wrapper_scope(normalized)
    normalized_out: Dict[str, Dict[str, Any]] = {}
    for fid, rec in records.items():
        note = _clean(rec.get("note") or rec.get("reason") or rec.get("说明") or "")
        approver = _clean(
            rec.get("approvedBy") or rec.get("approver") or rec.get("approved_by")
            or rec.get("批准人") or ""
        )
        rec_project = _clean(
            rec.get("projectId") or rec.get("project_id") or rec.get("project")
            or rec.get("工程") or ""
        )
        rec_audit = _clean(rec.get("auditId") or rec.get("audit_id") or rec.get("audit") or "")
        rec_scope = _clean(rec.get("scope") or rec.get("适用范围") or "")
        expires_raw = _clean(
            rec.get("expiresAt") or rec.get("expires_at") or rec.get("validUntil")
            or rec.get("valid_until") or rec.get("expiry") or rec.get("expires") or rec.get("有效期至") or ""
        )
        reasons: List[str] = []
        def _add_reason(reason: str) -> None:
            if reason and reason not in reasons:
                reasons.append(reason)

        if not note:
            _add_reason("缺少说明")
        if not approver:
            _add_reason("缺少批准人")
        status_raw = _clean(
            rec.get("status") or rec.get("state") or rec.get("approvalStatus")
            or rec.get("approval_status") or ""
        )
        status_text = status_raw.lower()
        if status_text in _WAIVER_REVOKED_STATUS or any(
            _truthy_waiver_flag(rec.get(key))
            for key in ("revoked", "withdrawn", "cancelled", "canceled")
        ):
            _add_reason("豁免已撤销")
        elif status_text:
            # 显式状态必须命中批准白名单；rejected / pending / 未知状态都不得生效
            if status_text not in _WAIVER_APPROVED_STATUS:
                if status_text in _WAIVER_NON_APPROVED_STATUS:
                    _add_reason(f"豁免未批准（状态：{status_raw}）")
                else:
                    _add_reason(f"豁免状态无法识别（{status_raw}），不得视为已批准")
        if "approved" in rec and not _truthy_waiver_flag(rec.get("approved")):
            _add_reason("豁免未批准")
        # v0.6.7 复核修复：记录声明了工程/批次/适用范围时，缺少对应当前上下文即判无效，
        # 避免同一 findingId 的工程专属豁免在无上下文调用中跨工程生效。
        expiry_state = _waiver_expiry_status(expires_raw)
        if expiry_state == "expired":
            _add_reason("豁免已过期")
        elif expiry_state == "invalid":
            _add_reason("豁免有效期格式无效")
        if rec_project and rec_project.lower() not in _GLOBAL_SCOPE_VALUES:
            if not ctx_project:
                _add_reason("缺少当前工程上下文，无法确认工程专属豁免")
            elif rec_project.lower() != ctx_project.lower():
                _add_reason("不属于当前工程")
        if rec_audit and rec_audit.lower() not in _GLOBAL_SCOPE_VALUES:
            if not ctx_audit:
                _add_reason("缺少当前审计批次上下文，无法确认工程专属豁免")
            elif rec_audit.lower() != ctx_audit.lower():
                _add_reason("不属于当前审计批次")
        if rec_scope and rec_scope.lower() not in _GLOBAL_SCOPE_VALUES:
            if not ctx_scope:
                _add_reason("缺少当前适用范围上下文，无法确认工程专属豁免")
            elif rec_scope.lower() != ctx_scope.lower():
                _add_reason("适用范围不匹配")
        normalized_out[fid] = {
            "findingId": fid,
            "note": note,
            "approvedBy": approver,
            "at": _clean(rec.get("at") or rec.get("date") or ""),
            "scope": rec_scope,
            "projectId": rec_project,
            "auditId": rec_audit,
            "expiresAt": expires_raw,
            "status": status_text,
            "valid": not reasons,
            "invalidReasons": reasons,
            "raw": rec,
        }
    return normalized_out


def _approved_check(items: Sequence[BomItem], raw: Any, required: bool) -> Dict[str, Any]:
    """批准物料核对：企业批量生产时 BOM 有效行必须命中批准清单且不得使用禁用料号。"""
    norm = normalize_approved(raw)
    if norm is None:
        return {
            "key": "approved",
            "label": CHECK_LABELS["approved"],
            "status": "missing" if required else "skipped",
            "required": required,
            "message": "未提供批准物料清单（approved）",
            "errorCount": 0,
            "warningCount": 0,
            "issueCount": 0,
            "details": {},
        }
    if not norm.get("formatValid", True):
        return {
            "key": "approved",
            "label": CHECK_LABELS["approved"],
            "status": "failed",
            "required": required,
            "message": "批准物料清单格式无效：" + (norm.get("formatError") or "应为列表或对象"),
            "errorCount": 1,
            "warningCount": 0,
            "issueCount": 1,
            "details": {
                "source": norm.get("source") or "",
                "approvedCount": 0,
                "rejectedCount": len(norm.get("rejected") or []),
                "unknownStatuses": norm.get("unknownDetails") or [],
                "formatValid": False,
            },
        }
    approved_set = set(norm.get("parts") or [])
    rejected_set = set(norm.get("rejected") or [])
    unknown_set = set(norm.get("unknown") or [])
    unknown_details = norm.get("unknownDetails") or []
    active = [it for it in items if (it.assembly_status or "").lower() not in {"dnp", "optional"}]
    matched = 0
    unmatched: List[Dict[str, Any]] = []
    rejected_rows: List[Dict[str, Any]] = []
    for it in active:
        keys = {
            pn.strip().upper() for pn in (it.supplier_pn, it.mpn) if pn and pn.strip()
        }
        row_info = {
            "designators": list(it.designators or []),
            "mpn": it.mpn or "",
            "supplier_pn": it.supplier_pn or "",
            "row": it.row_number,
        }
        if keys & rejected_set:
            rejected_rows.append(row_info)
        elif keys & approved_set:
            matched += 1
        else:
            unmatched.append(row_info)
    total = len(active)
    errors = len(unmatched) + len(rejected_rows)
    if unknown_set:
        # 未知批准状态不得默认放行，即使当前行未使用该料号也视为清单数据问题
        errors += len(unknown_details) or len(unknown_set)
    if unknown_set:
        parts = [f"清单含 {len(unknown_details) or len(unknown_set)} 条无法识别的批准状态"]
        if unmatched:
            parts.append(f"{len(unmatched)} 行未在批准清单中")
        if rejected_rows:
            parts.append(f"{len(rejected_rows)} 行使用了禁用/未批准料号")
        status = "failed"
        message = "批准物料核对未通过：" + "，".join(parts)
    elif errors:
        parts = []
        if unmatched:
            parts.append(f"{len(unmatched)} 行未在批准清单中")
        if rejected_rows:
            parts.append(f"{len(rejected_rows)} 行使用了禁用/未批准料号")
        status = "failed"
        message = "批准物料核对未通过：" + "，".join(parts)
    else:
        status = "passed"
        message = f"批准物料核对通过：{matched}/{total} 行均命中批准清单"
    return {
        "key": "approved",
        "label": CHECK_LABELS["approved"],
        "status": status,
        "required": required,
        "message": message,
        "errorCount": errors,
        "warningCount": 0,
        "issueCount": errors,
        "details": {
            "source": norm.get("source") or "",
            "approvedCount": len(approved_set),
            "rejectedCount": len(rejected_set),
            "unknownStatuses": unknown_details,
            "matchedRows": matched,
            "totalRows": total,
            "unmatched": unmatched,
            "rejected": rejected_rows,
        },
    }


def _change_record_check(raw: Any, required: bool, revision: str = "") -> Dict[str, Any]:
    """变更记录核对：企业批量生产要求有已记录/已应用（或显式无变更）的变更记录。"""
    if not isinstance(raw, dict):
        return {
            "key": "change_record",
            "label": CHECK_LABELS["change_record"],
            "status": "missing" if required else "skipped",
            "required": required,
            "message": "未提供变更记录（changeRecord）",
            "errorCount": 0,
            "warningCount": 0,
            "issueCount": 0,
            "details": {},
        }
    changes = raw.get("changes")
    if not isinstance(changes, list):
        changes = raw.get("autoFixes") if isinstance(raw.get("autoFixes"), list) else []
    no_change = bool(raw.get("noChange") or raw.get("no_change"))
    status_raw = _clean(raw.get("status")).lower()
    record_rev = _clean(raw.get("revision") or raw.get("revisionAfter") or raw.get("revision_after"))
    reasons: List[str] = []
    if status_raw in {"preview", "draft", "pending", "待确认", "草稿"}:
        reasons.append(f"变更记录状态为 {status_raw}，尚未最终应用/批准")
    if record_rev and _clean(revision) and record_rev != _clean(revision):
        reasons.append(f"变更记录修订号 {record_rev} 与当前修订号 {revision} 不一致")
    if not no_change and not changes and not _clean(raw.get("summary")):
        reasons.append("变更记录为空，且未声明本版无变更")
    if reasons:
        status = "review"
        message = "；".join(reasons)
    else:
        status = "passed"
        if no_change:
            message = "变更记录：显式声明本版无变更"
        else:
            tx = _clean(raw.get("transactionId") or raw.get("transaction_id") or "")
            message = f"变更记录已提供：{len(changes)} 项变更" + (f"（{tx}）" if tx else "")
    return {
        "key": "change_record",
        "label": CHECK_LABELS["change_record"],
        "status": status,
        "required": required,
        "message": message,
        "errorCount": 0,
        "warningCount": len(reasons),
        "issueCount": len(reasons),
        "details": {
            "status": status_raw or ("no_change" if no_change else "recorded"),
            "transactionId": _clean(raw.get("transactionId") or raw.get("transaction_id") or ""),
            "changeCount": len(changes),
            "noChange": no_change,
            "revision": record_rev,
            "source": _clean(raw.get("source") or ""),
            "reasons": reasons,
        },
    }


def _waivers_check(norm: Optional[Dict[str, Dict[str, Any]]], required: bool) -> Dict[str, Any]:
    """豁免记录核对：必须有说明和批准人；无豁免时传入空对象/空列表视为已确认。"""
    if norm is None:
        return {
            "key": "waivers",
            "label": CHECK_LABELS["waivers"],
            "status": "missing" if required else "skipped",
            "required": required,
            "message": "未提供豁免记录（如无豁免请传入空对象 {} 或空列表 []）",
            "errorCount": 0,
            "warningCount": 0,
            "issueCount": 0,
            "details": {},
        }
    invalid = [
        {
            "findingId": fid,
            "missing": [
                x for x, ok in (("说明", bool(r.get("note"))), ("批准人", bool(r.get("approvedBy")))) if not ok
            ],
            "reasons": list(r.get("invalidReasons") or []),
            "note": r.get("note", ""),
            "approvedBy": r.get("approvedBy", ""),
            "expiresAt": r.get("expiresAt", ""),
        }
        for fid, r in norm.items() if not r.get("valid")
    ]
    if invalid:
        status = "review"
        reason_set = []
        for item in invalid:
            for reason in item.get("reasons") or []:
                if reason not in reason_set:
                    reason_set.append(reason)
        detail = "、".join(reason_set) if reason_set else "缺少说明或批准人"
        message = f"{len(invalid)} 项豁免未生效：{detail}"
    else:
        status = "passed"
        message = "无豁免项" if not norm else f"豁免记录完整：{len(norm)} 项"
    return {
        "key": "waivers",
        "label": CHECK_LABELS["waivers"],
        "status": status,
        "required": required,
        "message": message,
        "errorCount": 0,
        "warningCount": len(invalid),
        "issueCount": len(invalid),
        "details": {
            "count": len(norm),
            "invalid": invalid,
            "items": [
                {k: v for k, v in r.items() if k != "raw"} for r in norm.values()
            ],
        },
    }


def _delivery_check(
    *,
    required: bool,
    items_count: int,
    snapshot: Optional[Dict[str, Any]],
    cpl: Any,
    verify_result: Optional[Dict[str, Any]],
    supply: Optional[Dict[str, Any]],
    approved_norm: Optional[Dict[str, Any]],
    change_norm: Any,
    waivers_norm: Optional[Dict[str, Dict[str, Any]]],
) -> Dict[str, Any]:
    """交付完整性：企业批量生产交付资料是否齐套（不判断电气正确性）。"""
    if not required:
        return {
            "key": "delivery",
            "label": CHECK_LABELS["delivery"],
            "status": "skipped",
            "required": False,
            "message": "当前场景不要求企业批量交付完整性检查",
            "errorCount": 0,
            "warningCount": 0,
            "issueCount": 0,
            "details": {},
        }
    presence = {
        "bom": items_count > 0,
        "snapshot": bool(isinstance(snapshot, dict) and (snapshot.get("boards") or snapshot.get("components"))),
        "cpl": cpl is not None,
        "catalog": verify_result is not None,
        "supply": bool(supply and supply.get("enabled")),
        "approved": approved_norm is not None,
        "changeRecord": isinstance(change_norm, dict),
        "waivers": waivers_norm is not None,
    }
    label_map = {
        "bom": "BOM", "snapshot": "工程快照", "cpl": "CPL", "catalog": "参数目录/核对结果",
        "supply": "供应链结果", "approved": "批准物料清单", "changeRecord": "变更记录",
        "waivers": "豁免记录",
    }
    missing = [label_map[k] for k, ok in presence.items() if not ok]
    if missing:
        status = "missing"
        message = "交付资料不完整：缺少 " + "、".join(missing)
    else:
        status = "passed"
        message = "交付资料齐全：BOM、工程快照、CPL、参数目录、供应链、批准物料、变更记录、豁免记录"
    return {
        "key": "delivery",
        "label": CHECK_LABELS["delivery"],
        "status": status,
        "required": required,
        "message": message,
        "errorCount": 0,
        "warningCount": 0,
        "issueCount": len(missing),
        "details": {"presence": presence, "missing": missing},
    }


def preflight_bom(
    items: Sequence[BomItem],
    *,
    snapshot: Optional[Dict[str, Any]] = None,
    cpl: Any = None,
    verify_result: Optional[Dict[str, Any]] = None,
    pcb_export: Optional[Dict[str, Any]] = None,
    source_meta: Optional[Dict[str, Any]] = None,
    profile: str = "personal",
    variant: str = "",
    revision: str = "",
    bom_name: str = "",
    supply: Optional[Dict[str, Any]] = None,
    boards: int = 1,
    rule_pack: str = "",
    approved: Any = None,
    change_record: Optional[Dict[str, Any]] = None,
    waivers: Any = None,
    waiver_context: Optional[Dict[str, Any]] = None,
    project_stale: bool = False,
    delivery_task: str = "",
    assembly_scope: str = "",
    manual_review_approved: bool = False,
) -> Dict[str, Any]:
    """执行打样前一键检查，返回带交付状态与检查清单的结构化结果。"""
    from .production_policy import resolve_delivery_task, evaluate_production_eligibility, parse_manual_review_approved

    if type(manual_review_approved) is not bool:
        raise ValueError(
            f"manual_review_approved 只接受布尔值，不接受 {type(manual_review_approved).__name__}"
        )
    profile_key = _clean(profile).lower() or "personal"
    if profile_key not in PREFLIGHT_PROFILES:
        raise ValueError(
            f"未知的交付场景模板：{profile}（可选：{', '.join(PREFLIGHT_PROFILES)}）"
        )
    cfg = PREFLIGHT_PROFILES[profile_key]
    required_checks = set(cfg["requiredChecks"])
    task_info = resolve_delivery_task(profile_key, delivery_task, assembly_scope)

    items_list = list(items)
    checks: List[Dict[str, Any]] = []
    approved_norm = normalize_approved(approved)
    # 豁免范围上下文：优先显式传入，其次读取工程快照/来源元数据上的工程与批次标识
    wctx: Dict[str, Any] = {}
    if isinstance(snapshot, dict):
        for key in ("projectId", "project", "project_id", "auditId", "audit_id", "scope"):
            if snapshot.get(key) not in (None, ""):
                wctx[key] = snapshot.get(key)
        for meta_key in ("meta", "sourceMeta", "source_meta"):
            meta_obj = snapshot.get(meta_key)
            if isinstance(meta_obj, dict):
                for key in ("projectId", "project", "project_id", "auditId", "audit_id", "scope"):
                    if key not in wctx and meta_obj.get(key) not in (None, ""):
                        wctx[key] = meta_obj.get(key)
    if isinstance(source_meta, dict):
        for key in ("projectId", "project", "project_id", "auditId", "audit_id", "scope"):
            if key not in wctx and source_meta.get(key) not in (None, ""):
                wctx[key] = source_meta.get(key)
    if isinstance(waiver_context, dict):
        wctx.update({k: v for k, v in waiver_context.items() if v not in (None, "")})
    waivers_norm = normalize_waivers(waivers, context=wctx)
    change_norm = change_record if isinstance(change_record, dict) else None

    # 1) BOM 结构审计（离线规则；仅有效豁免项从阻塞/待确认中剔除并留痕）
    raw_audit_issues = audit_items(items_list, rule_pack=rule_pack)
    waived_issue_ids = {
        fid for fid, rec in (waivers_norm or {}).items() if rec.get("valid")
    }
    audit_issues = []
    waived_audit_issues: List[Dict[str, Any]] = []
    seen_waived_ids: set[str] = set()
    for issue in raw_audit_issues:
        fid = finding_id_for_issue(issue)
        if fid in waived_issue_ids:
            rec = waivers_norm.get(fid) or {}
            seen_waived_ids.add(fid)
            waived_audit_issues.append({
                "findingId": fid,
                "rule": issue.rule,
                "level": issue.level,
                "designators": list(issue.designators or []),
                "message": issue.message,
                "waiverNote": rec.get("note", ""),
                "approvedBy": rec.get("approvedBy", ""),
                "waiverValid": True,
                "waiverInvalidReasons": [],
                "matchedIssue": True,
            })
            continue
        audit_issues.append(issue)
    # 保留全部豁免审计记录（包括无效或未匹配到当前问题的记录），便于复核留痕
    for fid, rec in (waivers_norm or {}).items():
        if fid in seen_waived_ids:
            continue
        matched = next((issue for issue in raw_audit_issues if finding_id_for_issue(issue) == fid), None)
        waived_audit_issues.append({
            "findingId": fid,
            "rule": getattr(matched, "rule", "") if matched else "",
            "level": getattr(matched, "level", "") if matched else "",
            "designators": list(getattr(matched, "designators", None) or []),
            "message": getattr(matched, "message", "豁免记录未匹配到当前审计问题") if matched else "豁免记录未匹配到当前审计问题",
            "waiverNote": rec.get("note", ""),
            "approvedBy": rec.get("approvedBy", ""),
            "waiverValid": bool(rec.get("valid")),
            "waiverInvalidReasons": list(rec.get("invalidReasons") or []),
            "matchedIssue": bool(matched),
        })
    audit_counts = summarize_issues(audit_issues)
    audit_errors = int(audit_counts.get("Error", 0))
    audit_warnings = int(audit_counts.get("Warning", 0))
    valid_waived_count = sum(
        1 for x in waived_audit_issues
        if x.get("waiverValid") is True and x.get("matchedIssue") is True
    )
    invalid_waived_count = sum(1 for x in waived_audit_issues if x.get("waiverValid") is not True)
    waiver_suffix = ""
    if waived_audit_issues:
        parts_text = [f"已豁免 {valid_waived_count} 项"]
        if invalid_waived_count:
            parts_text.append(f"{invalid_waived_count} 项豁免未生效")
        waiver_suffix = "（" + "，".join(parts_text) + "）"
    checks.append({
        "key": "bom_audit",
        "label": CHECK_LABELS["bom_audit"],
        "status": "failed" if audit_errors else ("review" if audit_warnings else "passed"),
        "required": "bom_audit" in required_checks,
        "message": (
            f"{audit_errors} 个阻塞问题，{audit_warnings} 个待确认事项"
            if (audit_errors or audit_warnings) else "BOM 离线规则未发现问题"
        ) + waiver_suffix,
        "errorCount": audit_errors,
        "warningCount": audit_warnings,
        "issueCount": len(audit_issues),
        "details": {
            "counts": audit_counts,
            "items": len(items_list),
            "issues": [_issue_to_dict(x) for x in audit_issues],
            "waivedIssues": waived_audit_issues,
        },
    })

    # 2) 数量与位号检查（独立小项，方便页面直接看到数量口径）
    missing_qty_rows = [it.row_number for it in items_list
                        if it.quantity is None or (isinstance(it.quantity, (int, float)) and it.quantity <= 0)]
    missing_designator_rows = [it.row_number for it in items_list if not it.designators]
    total_qty = sum(float(it.quantity or 0) for it in items_list)
    qty_errors = len(missing_qty_rows) + len(missing_designator_rows)
    checks.append({
        "key": "quantity",
        "label": CHECK_LABELS["quantity"],
        "status": "failed" if qty_errors else "passed",
        "required": "quantity" in required_checks,
        "message": (
            f"数量缺失/异常 {len(missing_qty_rows)} 行，位号缺失 {len(missing_designator_rows)} 行"
            if qty_errors else f"共 {len(items_list)} 行，齐套数量 {total_qty:g} 颗（单板）"
        ),
        "errorCount": qty_errors,
        "warningCount": 0,
        "issueCount": qty_errors,
        "details": {
            "rows": len(items_list),
            "totalQuantity": total_qty,
            "missingQuantityRows": missing_qty_rows,
            "missingDesignatorRows": missing_designator_rows,
        },
    })

    # 3) 参数真实性核对：复用 verify 结果（若提供）
    procurement_required = "procurement" in required_checks
    if verify_result is None:
        checks.append({
            "key": "procurement",
            "label": CHECK_LABELS["procurement"],
            "status": "missing" if procurement_required else "skipped",
            "required": procurement_required,
            "message": "未提供参数目录或采购核对结果",
            "errorCount": 0,
            "warningCount": 0,
            "issueCount": 0,
            "details": {},
        })
    else:
        pf = list(verify_result.get("findings") or [])
        p_errors = sum(1 for f in pf if f.get("level") == "Error")
        p_warnings = sum(1 for f in pf if f.get("level") == "Warning")
        p_items = list(verify_result.get("items") or [])
        unresolved = sum(1 for it in p_items if str(it.get("status") or "") in {
            "mismatch", "warning", "incomplete", "not_in_catalog", "ambiguous_identity", "no_part_number",
        })
        if p_errors:
            status = "failed"
            message = f"{p_errors} 个参数冲突"
        elif pf or unresolved:
            status = "review"
            message = f"{len(pf)} 个核对问题，{unresolved} 项未完成/需确认"
        else:
            status = "passed"
            message = "采购参数核对未发现冲突"
        checks.append({
            "key": "procurement",
            "label": CHECK_LABELS["procurement"],
            "status": status,
            "required": procurement_required,
            "message": message,
            "errorCount": p_errors,
            "warningCount": p_warnings,
            "issueCount": len(pf),
            "details": {
                "verificationId": verify_result.get("verificationId", ""),
                "findings": pf,
                "summary": verify_result.get("summary") or {},
                "metrics": (verify_result.get("summary") or {}).get("metrics") or {},
                "unresolvedItems": unresolved,
            },
        })

    # 4) 多源一致性：直接调用 v0.6.3 引擎
    consistency_required = "consistency" in required_checks
    consistency = check_consistency(
        items_list, snapshot, cpl, verify_result,
        source_meta=source_meta,
        profile=cfg["consistencyProfile"],
        variant=variant,
        revision=revision,
        bom_name=bom_name,
        pcb_export=pcb_export,
    )
    cons_conclusion = consistency.get("conclusion") or {}
    cons_status_raw = cons_conclusion.get("status") or ""
    if cons_status_raw == "PASS":
        cons_status = "passed"
    elif cons_status_raw == "BLOCKED":
        cons_status = "failed"
    elif cons_status_raw == "REVIEW":
        cons_status = "review"
    else:  # INCOMPLETE
        cons_status = "missing" if consistency_required else "skipped"
    cons_counts = consistency.get("counts") or {}
    checks.append({
        "key": "consistency",
        "label": CHECK_LABELS["consistency"],
        "status": cons_status,
        "required": consistency_required,
        "message": cons_conclusion.get("summary") or "",
        "errorCount": int(cons_counts.get("Error", 0)),
        "warningCount": int(cons_counts.get("Warning", 0)),
        "issueCount": len(consistency.get("issues") or []),
        "details": {
            "consistencyStatus": cons_status_raw,
            "states": cons_conclusion.get("states") or [],
            "requiredMissing": cons_conclusion.get("requiredMissing") or [],
            "consistencyProfile": consistency.get("profile") or cfg["consistencyProfile"],
            "counts": cons_counts,
            "issues": consistency.get("issues") or [],
        },
    })

    # 4.1) CPL ↔ 工程快照坐标校验（P0-02：是否必需由明确交付任务类型/装配范围决定）
    coord_required = bool(task_info.get("requiresCoordinateValidation"))
    cpl_sv = consistency.get("cplSnapshotValidation") or {}
    coord_status_raw = _clean(cpl_sv.get("status")).upper()
    cpl_was_provided = cpl is not None
    if coord_status_raw == "PASSED" and cpl_sv.get("checked") and int(cpl_sv.get("compared") or 0) > 0:
        coord_chk_status = "passed"
        coord_msg = (
            f"PCB 与贴片坐标一致：已比对 {int(cpl_sv.get('compared') or 0)} 个位号，"
            f"匹配 {int(cpl_sv.get('matched') or 0)}，不一致 {int(cpl_sv.get('mismatched') or 0)}"
        )
        coord_err = 0
    elif coord_status_raw == "FAILED":
        coord_chk_status = "failed"
        coord_msg = "发现 PCB 与贴片坐标不一致：" + (_clean(cpl_sv.get("reason")) or "坐标校验失败")
        coord_err = max(1, int(cpl_sv.get("mismatched") or 0) or 1)
    elif coord_required:
        coord_chk_status = "missing" if not cpl_was_provided else "failed"
        if not cpl_was_provided:
            coord_msg = "SMT 贴片交付任务必须提供 CPL 坐标文件，当前缺少 CPL"
        elif coord_status_raw == "UNVERIFIED":
            coord_msg = "坐标尚未完成验证（UNVERIFIED）：" + (_clean(cpl_sv.get("reason")) or "缺少可确认的坐标基准或单位")
        else:
            coord_msg = "SMT 贴片交付任务必须完成坐标验证，当前状态=" + (coord_status_raw or "MISSING")
        coord_err = 1
    elif cpl_was_provided:
        coord_chk_status = "failed" if coord_status_raw in {"UNVERIFIED", "MISSING", ""} else "review"
        coord_msg = "已提供 CPL 但尚未完成坐标验证：" + (_clean(cpl_sv.get("reason")) or coord_status_raw or "缺少快照")
        coord_err = 1 if coord_chk_status == "failed" else 0
    else:
        coord_chk_status = "skipped"
        coord_msg = "当前交付任务无需贴片坐标校验（未提供 CPL）"
        coord_err = 0
    checks.append({
        "key": "coordinate_validation",
        "label": "CPL ↔ 工程快照坐标校验",
        "status": coord_chk_status,
        "required": coord_required,
        "message": coord_msg,
        "errorCount": coord_err if coord_chk_status == "failed" else 0,
        "warningCount": 1 if coord_chk_status == "review" else 0,
        "issueCount": coord_err,
        "details": {
            "status": coord_status_raw or "MISSING",
            "checked": bool(cpl_sv.get("checked")),
            "compared": int(cpl_sv.get("compared") or 0),
            "matched": int(cpl_sv.get("matched") or 0),
            "mismatched": int(cpl_sv.get("mismatched") or 0),
            "reason": _clean(cpl_sv.get("reason")),
            "deliveryTask": task_info.get("deliveryTask") or "",
            "requiresCoordinateValidation": coord_required,
        },
    })

    # 5) 供应链与库存（只读传入结果）
    checks.append(_supply_check(supply, "supply" in required_checks))

    # 6) 采购数量与成本估算（只读传入报价）
    checks.append(_estimate_check(items_list, supply, "estimate" in required_checks, boards=boards))

    # 7) 企业批量生产：批准物料 / 变更记录 / 豁免记录 / 交付完整性
    checks.append(_approved_check(items_list, approved, "approved" in required_checks))
    checks.append(_change_record_check(change_norm, "change_record" in required_checks,
                                       revision=revision or ((snapshot or {}).get("revision") if isinstance(snapshot, dict) else "") or ""))
    checks.append(_waivers_check(waivers_norm, "waivers" in required_checks))
    checks.append(_delivery_check(
        required="delivery" in required_checks,
        items_count=len(items_list),
        snapshot=snapshot,
        cpl=cpl,
        verify_result=verify_result,
        supply=supply,
        approved_norm=approved_norm,
        change_norm=change_norm,
        waivers_norm=waivers_norm,
    ))
    if project_stale:
        checks.append({
            "key": "project_state",
            "label": "工程快照与 BOM 版本一致性",
            "status": "review",
            "required": False,
            "message": "工程快照存在影响 BOM 的变化，本次检查仍基于旧 BOM，不能作为完整通过结论；请重新读取/上传最新 BOM 后复检。",
            "errorCount": 0,
            "warningCount": 1,
            "issueCount": 1,
            "details": {"stale": True},
        })

    # ---- 汇总交付状态 ----
    check_counts = {k: sum(1 for c in checks if c["status"] == k)
                    for k in ("passed", "failed", "review", "missing", "skipped")}
    required_checks_list = [c for c in checks if c["required"]]
    completed_required = sum(1 for c in required_checks_list if c["status"] == "passed")
    total_required = len(required_checks_list)
    missing_required = [c["key"] for c in required_checks_list
                        if c["status"] in {"missing", "skipped"}]
    failed_checks = [c["key"] for c in checks if c["status"] == "failed"]
    review_checks = [c["key"] for c in checks if c["status"] == "review"]

    blocking_count = sum(int(c.get("errorCount") or 0) for c in checks if c["status"] == "failed")
    review_count = sum(int(c.get("warningCount") or 0) for c in checks if c["status"] == "review")

    states: List[str] = []
    if failed_checks:
        states.append("BLOCKED")
    if missing_required:
        states.append("INCOMPLETE")
    if review_checks:
        states.append("REVIEW")
    if not states:
        states.append("PASS")
    status = states[0]

    if status == "BLOCKED":
        summary = f"存在 {blocking_count} 个阻塞问题"
        if missing_required:
            summary += f"，同时缺少必需检查：{'、'.join(CHECK_LABELS.get(k, k) for k in missing_required)}"
    elif status == "INCOMPLETE":
        summary = "缺少必需检查数据：" + "、".join(CHECK_LABELS.get(k, k) for k in missing_required)
    elif status == "REVIEW":
        summary = f"存在 {review_count} 个需要人工确认的事项"
    else:
        summary = "指定范围内的必需检查已完成并满足策略"

    # 阻塞/待确认明细（页面 [查看阻塞问题] 用）
    blocking_items: List[Dict[str, Any]] = []
    review_items: List[Dict[str, Any]] = []
    if project_stale:
        review_items.append({
            "source": "project_state", "level": "Warning", "rule": "project_stale_bom",
            "designators": [], "message": "工程快照已变化且影响 BOM，当前 BOM 已过期，请重新导入最新 BOM。",
        })
    for issue in audit_issues:
        target = blocking_items if issue.level == "Error" else (review_items if issue.level == "Warning" else None)
        if target is not None:
            target.append({
                "source": "bom_audit", "level": issue.level, "rule": issue.rule,
                "designators": list(issue.designators or []), "message": issue.message,
            })
    if verify_result is not None:
        for f in verify_result.get("findings") or []:
            target = blocking_items if f.get("level") == "Error" else review_items
            target.append({
                "source": "procurement", "level": f.get("level") or "", "rule": f.get("rule") or "",
                "designators": list(f.get("designators") or []), "message": f.get("message") or "",
            })
    for f in consistency.get("issues") or []:
        target = blocking_items if f.get("level") == "Error" else review_items
        target.append({
            "source": "consistency", "level": f.get("level") or "", "rule": f.get("rule") or "",
            "designators": list(f.get("designators") or []), "message": f.get("message") or "",
        })
    # 坐标校验未通过/未验证/缺失时给出独立阻塞项，避免仅淹没在多源问题里或 compared=0 时显示“错误 0 个”
    if coord_chk_status == "failed":
        blocking_items.append({
            "source": "coordinate_validation", "level": "Error",
            "rule": "pcb_cpl_coordinate_unverified" if coord_status_raw == "UNVERIFIED" else (
                "pcb_cpl_coordinate_missing" if not cpl_was_provided else "pcb_cpl_coordinate_mismatch"),
            "designators": list(cpl_sv.get("mismatchedDesignators") or []),
            "message": coord_msg,
        })
    approved_check = next((c for c in checks if c["key"] == "approved"), {})
    approved_details = approved_check.get("details") or {}
    for row in approved_details.get("unmatched") or []:
        blocking_items.append({
            "source": "approved", "level": "Error", "rule": "material_not_approved",
            "designators": list(row.get("designators") or []),
            "message": "物料未在企业批准物料清单中：" + (row.get("mpn") or row.get("supplier_pn") or "（无料号）"),
        })
    for row in approved_details.get("rejected") or []:
        blocking_items.append({
            "source": "approved", "level": "Error", "rule": "material_rejected",
            "designators": list(row.get("designators") or []),
            "message": "物料使用了禁用/未批准料号：" + (row.get("mpn") or row.get("supplier_pn") or "（无料号）"),
        })
    change_check = next((c for c in checks if c["key"] == "change_record"), {})
    for reason in (change_check.get("details") or {}).get("reasons") or []:
        review_items.append({
            "source": "change_record", "level": "Warning", "rule": "change_record_review",
            "designators": [], "message": reason,
        })
    waivers_check = next((c for c in checks if c["key"] == "waivers"), {})
    for bad in (waivers_check.get("details") or {}).get("invalid") or []:
        review_items.append({
            "source": "waivers", "level": "Warning", "rule": "waiver_incomplete",
            "designators": [bad.get("findingId") or ""],
            "message": "豁免记录缺少：" + "、".join(bad.get("missing") or []),
        })

    actions: List[str] = []
    if blocking_items:
        actions.append("查看阻塞问题并修复后重新检查")
    if missing_required or missing_required:
        actions.append("补充缺失的必需资料（工程快照/PCB/CPL/参数目录/供应链核对）")
    if review_items or review_checks:
        actions.append("人工确认待确认事项，必要时标记豁免")
    if not actions:
        actions.append("可进入交付包生成（v0.6.5 生产交付中心）")

    conclusion = {
        "status": status,
        "states": states,
        "summary": summary,
        "blockingCount": blocking_count,
        "reviewCount": review_count,
        "requiredMissing": missing_required,
        "checklistCounts": check_counts,
        "completedRequired": completed_required,
        "totalRequired": total_required,
        "disclaimer": _PREFLIGHT_DISCLAIMER,
    }

    result = {
        "schemaVersion": PREFLIGHT_VERSION,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "profile": profile_key,
        "profileLabel": cfg["label"],
        "deliveryTask": task_info.get("deliveryTask") or "",
        "deliveryTaskConflicts": list(task_info.get("conflicts") or []),
        "assemblyScope": task_info.get("assemblyScope") or "",
        "requiresCoordinateValidation": bool(task_info.get("requiresCoordinateValidation")),
        "manualReviewApproved": (manual_review_approved is True),
        "profileConfig": {
            "label": cfg["label"],
            "description": cfg["description"],
            "requiredChecks": list(cfg["requiredChecks"]),
            "consistencyProfile": cfg["consistencyProfile"],
        },
        "projectName": (snapshot or {}).get("projectName") or bom_name or "",
        "variant": variant or ((snapshot or {}).get("variant") if isinstance(snapshot, dict) else "") or "",
        "revision": revision or ((snapshot or {}).get("revision") if isinstance(snapshot, dict) else "") or "",
        "checklist": checks,
        "checklistCounts": check_counts,
        "conclusion": conclusion,
        "status": status,
        "states": states,
        "summary": summary,
        "blockingItems": blocking_items,
        "reviewItems": review_items,
        "missingChecks": missing_required,
        "actions": actions,
        "audit": {"counts": audit_counts},
        "consistency": {
            "status": cons_status_raw,
            "counts": cons_counts,
            "profile": consistency.get("profile") or cfg["consistencyProfile"],
            "issueCount": len(consistency.get("issues") or []),
            "sources": consistency.get("sources") or {},
            "matrix": consistency.get("matrix") or [],
            "cplSnapshotValidation": consistency.get("cplSnapshotValidation") or {},
        },
        # 任务 01：把独立的快照↔CPL 坐标校验结果透出到预检结果，避免只存在于规则深处
        "cplSnapshotValidation": consistency.get("cplSnapshotValidation") or {},
        "procurement": {
            "available": verify_result is not None,
            "verificationId": (verify_result or {}).get("verificationId", ""),
            "findingCount": len((verify_result or {}).get("findings") or []),
        },
        "supply": {
            "available": bool(supply and supply.get("enabled")),
            "status": (supply or {}).get("status") or "",
            "coverage": (supply or {}).get("coverage") or {},
        },
        "estimate": next((c.get("details") for c in checks if c["key"] == "estimate"), {}),
        "approved": next((c.get("details") for c in checks if c["key"] == "approved"), {}),
        "changeRecord": next((c.get("details") for c in checks if c["key"] == "change_record"), {}),
        "waivers": next((c.get("details") for c in checks if c["key"] == "waivers"), {}),
        "delivery": next((c.get("details") for c in checks if c["key"] == "delivery"), {}),
        "waivedAuditIssues": waived_audit_issues,
        "disclaimer": _PREFLIGHT_DISCLAIMER,
    }
    eligibility = evaluate_production_eligibility(
        preflight=result,
        snapshot_validation=cpl_sv,
        cpl_present=cpl_was_provided,
        cpl_validation_ok=True,
        manual_review_approved=(manual_review_approved is True),
    )
    result["productionEligibility"] = eligibility
    result["productionEligible"] = bool(eligibility.get("eligible"))
    result["blockingReasons"] = list(eligibility.get("blockingReasons") or [])
    return result


def preflight_markdown(result: Dict[str, Any]) -> str:
    """生成打样前一键检查 Markdown 报告。"""
    c = result.get("conclusion") or {}
    lines: List[str] = [
        "# EasyBOM 打样前检查报告",
        "",
        f"- 工程：`{result.get('projectName') or '—'}`",
        f"- 交付场景：**{result.get('profileLabel') or result.get('profile') or ''}**（`{result.get('profile') or ''}`）",
        f"- 状态：**{c.get('status', '')}** — {c.get('summary', '')}",
        f"- 同时存在状态：{', '.join(c.get('states') or [])}",
        f"- 已完成必需检查：{c.get('completedRequired', 0)} / {c.get('totalRequired', 0)}",
        f"- 生成时间：{result.get('generatedAt', '')}",
        "",
        "## 检查清单",
        "",
        "| 检查项 | 必需 | 状态 | 问题数 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for chk in result.get("checklist") or []:
        lines.append(
            f"| {chk.get('label')} | {'是' if chk.get('required') else '否'} | "
            f"{chk.get('status')} | {chk.get('issueCount', 0)} | {chk.get('message', '')} |"
        )
    lines.extend(["", "## 阻塞问题", ""])
    blocking = result.get("blockingItems") or []
    if not blocking:
        lines.append("无。")
    else:
        for it in blocking:
            refs = ", ".join(it.get("designators") or []) or "—"
            lines.append(f"- [{it.get('level')}] `{it.get('rule')}` {refs}：{it.get('message')}")
    lines.extend(["", "## 待确认事项", ""])
    review = result.get("reviewItems") or []
    if not review:
        lines.append("无。")
    else:
        for it in review:
            refs = ", ".join(it.get("designators") or []) or "—"
            lines.append(f"- [{it.get('level')}] `{it.get('rule')}` {refs}：{it.get('message')}")
    missing = result.get("missingChecks") or []
    lines.extend(["", "## 缺少的必需检查", ""])
    lines.append("、".join(CHECK_LABELS.get(k, k) for k in missing) if missing else "无。")
    lines.extend(["", "## 下一步", ""])
    for act in result.get("actions") or []:
        lines.append(f"- {act}")
    lines.extend(["", f"> {result.get('disclaimer', _PREFLIGHT_DISCLAIMER)}", ""])
    return "\n".join(lines)


def preflight_html(result: Dict[str, Any]) -> str:
    """自包含 HTML 报告，可直接打印为 PDF。"""
    c = result.get("conclusion") or {}
    status = _clean(c.get("status")) or "UNKNOWN"
    color = {"PASS": "#047857", "REVIEW": "#b45309", "BLOCKED": "#b91c1c", "INCOMPLETE": "#475569"}.get(status, "#475569")
    rows = []
    for chk in result.get("checklist") or []:
        rows.append(
            "<tr><td>" + _html.escape(str(chk.get("label") or "")) + "</td>"
            + "<td>" + ("是" if chk.get("required") else "否") + "</td>"
            + "<td>" + _html.escape(str(chk.get("status") or "")) + "</td>"
            + "<td>" + _html.escape(str(chk.get("message") or "")) + "</td></tr>"
        )
    blocking = result.get("blockingItems") or []
    blocking_html = ""
    if blocking:
        for it in blocking:
            refs = ", ".join(it.get("designators") or []) or "—"
            blocking_html += (
                "<li><b>[" + _html.escape(str(it.get("level") or "")) + "]</b> "
                + _html.escape(str(it.get("rule") or "")) + " " + _html.escape(refs) + "："
                + _html.escape(str(it.get("message") or "")) + "</li>"
            )
    else:
        blocking_html = "<li>无。</li>"
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>EasyBOM 打样前检查报告</title>
<style>body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:24px;color:#1f2328;line-height:1.6}}
table{{border-collapse:collapse;width:100%;margin:12px 0}}th,td{{border:1px solid #d0d7de;padding:6px 9px;text-align:left;font-size:13px}}
th{{background:#f6f8fa}}.badge{{display:inline-block;padding:3px 10px;border-radius:12px;color:#fff;background:{color};font-weight:600}}
@media print{{body{{margin:10mm}}}}</style></head><body>
<h1>EasyBOM 打样前检查报告</h1>
<p><b>工程：</b>{_html.escape(str(result.get('projectName') or '—'))} · <b>交付场景：</b>{_html.escape(str(result.get('profileLabel') or result.get('profile') or ''))}</p>
<p><b>状态：</b><span class="badge">{_html.escape(status)}</span> {_html.escape(str(c.get('summary') or ''))}</p>
<p><b>同时存在状态：</b>{_html.escape(', '.join(c.get('states') or []))} · <b>已完成必需检查：</b>{c.get('completedRequired', 0)} / {c.get('totalRequired', 0)}</p>
<h2>检查清单</h2>
<table><thead><tr><th>检查项</th><th>必需</th><th>状态</th><th>说明</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<h2>阻塞问题</h2><ul>{blocking_html}</ul>
<p style="color:#57606a;font-size:12px">{_html.escape(str(result.get('disclaimer') or _PREFLIGHT_DISCLAIMER))}</p>
</body></html>"""


def write_preflight_report(result: Dict[str, Any], path: str | Path) -> Path:
    """按扩展名写出 .json / .md / .html 报告。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    suffix = target.suffix.lower()
    if suffix == ".json":
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    elif suffix in (".md", ".markdown"):
        target.write_text(preflight_markdown(result), encoding="utf-8")
    elif suffix in (".html", ".htm"):
        target.write_text(preflight_html(result), encoding="utf-8")
    else:
        raise ValueError("报告输出仅支持 .json / .md / .html")
    return target


def preflight_files(
    bom_path: str | Path,
    *,
    snapshot_path: Optional[str] = None,
    pcb_path: Optional[str] = None,
    cpl_path: Optional[str] = None,
    catalog_path: Optional[str] = None,
    meta_path: Optional[str] = None,
    supply_path: Optional[str] = None,
    approved_path: Optional[str] = None,
    change_record_path: Optional[str] = None,
    waivers_path: Optional[str] = None,
    profile: str = "personal",
    variant: str = "",
    revision: str = "",
    boards: int = 1,
    rule_pack: str = "",
) -> Dict[str, Any]:
    """从文件执行打样前一键检查（CLI 入口）。"""
    from .consistency import parse_pcb_export
    from .cpl import parse_cpl
    from .io import load_bom
    from .verify import ParameterCatalog, verify_bom_file

    bom_file = Path(bom_path)
    items = load_bom(bom_file)
    snapshot = None
    if snapshot_path:
        snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8-sig"))
    pcb_export = parse_pcb_export(Path(pcb_path)) if pcb_path else None
    cpl = parse_cpl(Path(cpl_path)) if cpl_path else None
    verify_result = None
    if catalog_path:
        catalog = ParameterCatalog.from_file(Path(catalog_path))
        verify_result = verify_bom_file(Path(bom_path), catalog)
    supply = None
    if supply_path:
        supply = json.loads(Path(supply_path).read_text(encoding="utf-8-sig"))
        if isinstance(supply, dict) and "enabled" not in supply:
            supply = {"enabled": True, **supply}
    source_meta = None
    if meta_path:
        source_meta = json.loads(Path(meta_path).read_text(encoding="utf-8-sig"))
    approved_raw = None
    if approved_path:
        approved_raw = json.loads(Path(approved_path).read_text(encoding="utf-8-sig"))
    change_record = None
    if change_record_path:
        change_record = json.loads(Path(change_record_path).read_text(encoding="utf-8-sig"))
    waivers_raw = None
    if waivers_path:
        waivers_raw = json.loads(Path(waivers_path).read_text(encoding="utf-8-sig"))
    # 复用 check_consistency_files 的 sidecar 元数据读取能力：把显式 meta 合并到结果中
    return preflight_bom(
        items,
        snapshot=snapshot,
        cpl=cpl,
        verify_result=verify_result,
        pcb_export=pcb_export,
        source_meta=source_meta,
        profile=profile,
        variant=variant,
        revision=revision,
        bom_name=bom_file.name,
        supply=supply,
        boards=boards,
        rule_pack=rule_pack,
        approved=approved_raw,
        change_record=change_record,
        waivers=waivers_raw,
    )
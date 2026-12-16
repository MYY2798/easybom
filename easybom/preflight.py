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

PREFLIGHT_VERSION = "1.0"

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
        "requiredChecks": ["bom_audit", "quantity", "procurement", "consistency", "supply", "estimate"],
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
) -> Dict[str, Any]:
    """执行打样前一键检查，返回带交付状态与检查清单的结构化结果。"""
    profile_key = _clean(profile).lower() or "personal"
    if profile_key not in PREFLIGHT_PROFILES:
        raise ValueError(
            f"未知的交付场景模板：{profile}（可选：{', '.join(PREFLIGHT_PROFILES)}）"
        )
    cfg = PREFLIGHT_PROFILES[profile_key]
    required_checks = set(cfg["requiredChecks"])

    items_list = list(items)
    checks: List[Dict[str, Any]] = []

    # 1) BOM 结构审计（离线规则）
    audit_issues = audit_items(items_list, rule_pack=rule_pack)
    audit_counts = summarize_issues(audit_issues)
    audit_errors = int(audit_counts.get("Error", 0))
    audit_warnings = int(audit_counts.get("Warning", 0))
    checks.append({
        "key": "bom_audit",
        "label": CHECK_LABELS["bom_audit"],
        "status": "failed" if audit_errors else ("review" if audit_warnings else "passed"),
        "required": "bom_audit" in required_checks,
        "message": (
            f"{audit_errors} 个阻塞问题，{audit_warnings} 个待确认事项"
            if (audit_errors or audit_warnings) else "BOM 离线规则未发现问题"
        ),
        "errorCount": audit_errors,
        "warningCount": audit_warnings,
        "issueCount": len(audit_issues),
        "details": {
            "counts": audit_counts,
            "items": len(items_list),
            "issues": [_issue_to_dict(x) for x in audit_issues],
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

    # 5) 供应链与库存（只读传入结果）
    checks.append(_supply_check(supply, "supply" in required_checks))

    # 6) 采购数量与成本估算（只读传入报价）
    checks.append(_estimate_check(items_list, supply, "estimate" in required_checks, boards=boards))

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

    return {
        "schemaVersion": PREFLIGHT_VERSION,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "profile": profile_key,
        "profileLabel": cfg["label"],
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
        },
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
        "disclaimer": _PREFLIGHT_DISCLAIMER,
    }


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
    )
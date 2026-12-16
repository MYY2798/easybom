"""审计结果自然语言追问：规则问答 + 可选大模型解释。

默认完全本地、不联网：按位号/规则关键词/下单关键词从当前审计结果里取事实回答。
用户在页面勾选「用 AI 深答」且本机配置了 API Key 时，再把规则事实作为上下文
发给模型润色解释（仍以规则结果为准，不让模型编造料号/价格）。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from .rules import rule_action, rule_title, summarize_issues

_DESIGNATOR_RE = re.compile(r"\b([A-Za-z]{1,4}\d+[A-Za-z0-9_]*)\b")


def _issue_dict(issue: Any) -> Dict[str, Any]:
    if isinstance(issue, dict):
        return issue
    return {
        "level": getattr(issue, "level", "Info"),
        "rule": getattr(issue, "rule", ""),
        "designators": list(getattr(issue, "designators", None) or []),
        "message": getattr(issue, "message", ""),
        "suggestion": getattr(issue, "suggestion", ""),
        "row": getattr(issue, "row_number", 0),
    }


def _item_line(item: Any) -> str:
    refs = ", ".join(getattr(item, "designators", None) or [])
    parts = [refs or "—"]
    desc = getattr(item, "value", "") or getattr(item, "comment", "")
    if desc:
        parts.append(str(desc))
    fp = getattr(item, "footprint", "")
    if fp:
        parts.append(str(fp))
    spn = getattr(item, "supplier_pn", "")
    if spn:
        parts.append(str(spn))
    qty = getattr(item, "quantity", None)
    if qty is not None:
        parts.append(f"数量 {qty:g}")
    return " / ".join(parts)


def local_answer(question: str, items: List[Any], issues: List[Any],
                 order: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """纯本地规则问答，返回 ``{"answer", "engine", "matched"}``。"""
    q = (question or "").strip()
    if not q:
        return {"answer": "请输入问题，例如「R1 为什么报 Warning？」「有哪些 Error？」「这套要多少钱？」", "engine": "rules", "matched": "empty"}
    issue_dicts = [_issue_dict(i) for i in issues]
    counts = summarize_issues(issues)
    q_low = q.lower()

    # 1) 指定位号：列出该器件的字段、命中的全部问题、下单信息
    m = _DESIGNATOR_RE.search(q)
    if m:
        ref = m.group(1).upper()
        matched_items = [it for it in items if ref in {d.upper() for d in (getattr(it, "designators", None) or [])}]
        matched_issues = [i for i in issue_dicts if ref in {d.upper() for d in (i.get("designators") or [])}]
        if matched_items:
            lines = [f"位号 {ref}：" + "；".join(_item_line(it) for it in matched_items) + "。"]
            if matched_issues:
                lines.append(f"共命中 {len(matched_issues)} 条问题：")
                for i in matched_issues:
                    lines.append(f"- [{i['level']}] {rule_title(i['rule'])}：{i['message']} 建议：{i.get('suggestion') or rule_action(i['rule'])}")
            else:
                lines.append("当前规则没有在这颗料上报问题；如需深度复核可点「一键 AI 分析」。")
            # 下单行补充
            if order:
                for row in order.get("rows") or []:
                    if ref in (row.get("designators") or "").upper().split():
                        lines.append(f"下单参考：单套用量 {row.get('unitQty')}，本单需求 {row.get('needQty')}；"
                                     + (f"参考单价 ¥{row.get('price')}，预计采购 {row.get('buyQty')}，小计 ¥{row.get('subtotal')}。" if row.get("price") is not None else "未取得立创报价，价格以立创页面为准。"))
            return {"answer": "\n".join(lines), "engine": "rules", "matched": f"designator:{ref}"}
        return {"answer": f"当前 BOM 里没有找到位号 {ref}，请核对是否写错，或该器件不在本次审计结果中。", "engine": "rules", "matched": "designator-miss"}

    # 2) 下单 / 价格 / 预算
    if any(k in q for k in ("多少钱", "价格", "成本", "预算", "下单", "几套", "打样")):
        if not order:
            return {"answer": "当前会话没有下单清单，请先审计一份 BOM。", "engine": "rules", "matched": "order"}
        rows = order.get("rows") or []
        quoted = [r for r in rows if r.get("price") is not None]
        lines = [
            f"按 {order.get('boards', 1)} 套（1 套为 1 块完整板）计算：本工程 {order.get('uniqueParts', 0)} 种物料，"
            f"单套 {order.get('placementsPerBoard', 0)} 个用量，本单共需 {order.get('totalPlacements', 0)} 个。",
        ]
        if quoted and order.get("estimatedTotal") is not None:
            lines.append(f"已取得 {len(quoted)}/{len(rows)} 种立创参考报价，按起订量取整后预计约 ¥{order['estimatedTotal']:.2f}（不含运费/优惠，以立创页面为准）。")
        else:
            lines.append("当前没有立创参考报价；勾选上方「联网核对立创商城」后可显示参考价与预计合计。")
        if rows:
            lines.append("清单：" + "；".join(f"{r.get('designators')} {r.get('comment') or r.get('value') or ''}×{r.get('needQty')}" for r in rows[:6]))
        return {"answer": "\n".join(lines), "engine": "rules", "matched": "order"}

    # 3) 供应链 / 停产 / 库存 / 替代
    if any(k in q for k in ("停产", "库存", "替代", "交期", "rohs", "供应链", "缺货")):
        supply = [i for i in issue_dicts if i["rule"] in {
            "part_not_found", "part_lifecycle_risk", "stock_insufficient",
            "single_source", "rohs_risk", "footprint_supplier_mismatch", "moq_below", "price_missing"}]
        if supply:
            lines = [f"供应链相关共 {len(supply)} 条问题："]
            for i in supply[:12]:
                lines.append(f"- [{i['level']}] {rule_title(i['rule'])} {', '.join(i.get('designators') or [])}：{i['message']} 建议：{i.get('suggestion') or rule_action(i['rule'])}")
            return {"answer": "\n".join(lines), "engine": "rules", "matched": "supply"}
        return {"answer": "当前结果没有供应链问题。若还没勾选「联网核对立创商城」，勾选后会查库存/生命周期/RoHS/替代料并在这里解释。", "engine": "rules", "matched": "supply-empty"}

    # 4) 按规则/级别筛选
    rule_keywords = {
        "重复": ("duplicate_designator", "duplicate_part_row"),
        "封装": ("missing_footprint", "footprint_category_mismatch", "footprint_supplier_mismatch"),
        "料号": ("missing_manufacturer_pn", "missing_supplier_pn", "purchase_key_missing", "unresolved_placeholder", "mpn_series_only", "mpn_conflict"),
        "数量": ("quantity_invalid", "quantity_unparseable", "quantity_ref_mismatch", "zero_qty_unmarked"),
        "阻容": ("param_spec_missing", "comment_value_mismatch", "polarity_note_missing"),
    }
    selected = []
    if "error" in q_low or "错误" in q:
        selected = [i for i in issue_dicts if i["level"] == "Error"]
    elif "warning" in q_low or "警告" in q:
        selected = [i for i in issue_dicts if i["level"] == "Warning"]
    elif "info" in q_low or "提示" in q:
        selected = [i for i in issue_dicts if i["level"] == "Info"]
    else:
        for word, rules in rule_keywords.items():
            if word in q:
                selected = [i for i in issue_dicts if i["rule"] in rules or i["rule"].startswith("pack:")]
                break
    if selected:
        lines = [f"匹配到 {len(selected)} 条问题："]
        for i in selected[:15]:
            lines.append(f"- [{i['level']}] {rule_title(i['rule'])} {', '.join(i.get('designators') or [])}：{i['message']} 建议：{i.get('suggestion') or rule_action(i['rule'])}")
        if len(selected) > 15:
            lines.append(f"……其余 {len(selected) - 15} 条可在「问题清单」或「导出报告」中查看。")
        return {"answer": "\n".join(lines), "engine": "rules", "matched": "filter"}
    if any(k in q for k in ("error", "错误", "warning", "警告", "info", "提示")) and not selected:
        return {"answer": "当前结果没有该级别的问题，整体：Error 0 / Warning 0 / Info 0。", "engine": "rules", "matched": "filter-empty"}

    # 5) 怎么改 / 建议 / 下一步
    if any(k in q for k in ("怎么改", "修复", "建议", "下一步", "怎么办", "处理")):
        priority = sorted(issue_dicts, key=lambda i: {"Error": 0, "Warning": 1, "Info": 2}.get(i["level"], 3))
        if not priority:
            return {"answer": "当前没有需要修复的问题，可以直接进入下单清单。", "engine": "rules", "matched": "advice-empty"}
        lines = [f"当前共 {counts['Error']} 个 Error、{counts['Warning']} 个 Warning、{counts['Info']} 个 Info。优先处理："]
        for i in priority[:8]:
            lines.append(f"{len(lines)}. [{i['level']}] {rule_title(i['rule'])} {', '.join(i.get('designators') or [])}：{i.get('suggestion') or rule_action(i['rule'])}")
        lines.append("可在下方「修复建议」一键导出应用自动修正后的修订 BOM。")
        return {"answer": "\n".join(lines), "engine": "rules", "matched": "advice"}

    # 6) 默认概览
    lines = [
        f"当前 BOM：{len(items)} 行物料，规则命中 Error {counts['Error']} / Warning {counts['Warning']} / Info {counts['Info']}。",
    ]
    if issue_dicts:
        lines.append("可以先看：「R1 为什么报 Warning？」「有哪些 Error？」「怎么改？」「这套要多少钱？」")
    else:
        lines.append("没有规则问题；可以问「这套要多少钱？」查看打样下单清单。")
    return {"answer": "\n".join(lines), "engine": "rules", "matched": "overview"}


def maybe_ai_answer(question: str, local: Dict[str, Any], payload: Dict[str, Any],
                    use_ai: bool = False) -> Dict[str, Any]:
    """在本地规则事实之上调用已配置的大模型润色；失败回退本地答案并注明原因。"""
    if not use_ai:
        return local
    try:
        from . import ai as ai_adapter

        providers = ai_adapter._providers()
        if not providers:
            local = {**local, "note": "未配置 API Key，已使用本地规则回答。"}
            return local
        context = (
            f"用户问题：{question}\n"
            f"本地规则事实（请只基于这些事实回答，不要编造料号或价格）：\n{local.get('answer')}\n"
            f"统计：{payload.get('counts')}\n"
        )
        for provider in providers[:1]:
            req = ai_adapter._payload_from_prompt(provider, context, max_tokens=700)
            resp = ai_adapter._request_chat(provider, req)
            content = (resp.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
            if content:
                return {"answer": content, "engine": f"ai:{provider.display}", "matched": local.get("matched")}
        return {**local, "note": "模型没有返回内容，已使用本地规则回答。"}
    except Exception as exc:  # 网络/额度/配置问题都回退本地，不打断问答
        return {**local, "note": f"AI 深答不可用（{type(exc).__name__}: {exc}），已使用本地规则回答。"}
"""BOM 门禁（CI / 提交前检查）与结果摘要生成。

把审计结果变成可自动判定的退出码：
- ``--fail-level error``（默认）：存在 Error 就失败；
- ``--fail-level warning``：存在 Warning 或 Error 就失败；
- ``--fail-level info``：任何问题都失败；
- ``--fail-level none``：只出报告不拦截（用于观察期）；
- ``--ignore-rule`` 可按规则键/规则包标题放行已接受的历史问题。
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List

from .rules import rule_title, summarize_issues

_LEVEL_RANK = {"Info": 1, "Warning": 2, "Error": 3}


def evaluate_gate(issues: List[Any], fail_level: str = "error",
                  ignore_rules: Iterable[str] | None = None) -> Dict[str, Any]:
    """根据规则判定门禁是否通过；被忽略的规则不计入阻塞项，但仍计入统计。"""
    threshold = {"none": 99, "info": 1, "warning": 2, "error": 3}.get((fail_level or "error").lower(), 3)
    ignored = {str(r).strip() for r in (ignore_rules or []) if str(r).strip()}
    blocking: List[Any] = []
    waived: List[Any] = []
    for issue in issues:
        rule = getattr(issue, "rule", "")
        title = rule_title(rule)
        if rule in ignored or title in ignored or rule.split(":")[-1] in ignored:
            waived.append(issue)
            continue
        if _LEVEL_RANK.get(getattr(issue, "level", "Info"), 1) >= threshold:
            blocking.append(issue)
    return {
        "passed": not blocking,
        "failLevel": fail_level,
        "blocking": len(blocking),
        "waived": len(waived),
        "counts": summarize_issues(issues),
        "blockingRules": sorted({rule_title(getattr(i, "rule", "")) for i in blocking}),
    }


def gate_markdown(name: str, issues: List[Any], result: Dict[str, Any]) -> str:
    """给日志/飞书卡片用的简洁门禁摘要。"""
    status = "✅ 通过" if result["passed"] else "❌ 未通过"
    counts = result.get("counts") or {}
    lines = [
        f"## EasyBOM 门禁：{status}",
        f"- 对象：{name}",
        f"- 级别：Error {counts.get('Error', 0)} / Warning {counts.get('Warning', 0)} / Info {counts.get('Info', 0)}",
        f"- 判定阈值：{result.get('failLevel')}；阻塞 {result.get('blocking', 0)} 条；已忽略 {result.get('waived', 0)} 条",
    ]
    if result.get("blockingRules"):
        lines.append("- 阻塞规则：" + "、".join(result["blockingRules"][:12]))
    blocking = [i for i in issues if rule_title(getattr(i, "rule", "")) in (result.get("blockingRules") or [])]
    if blocking:
        lines.append("")
        lines.append("前 " + str(min(8, len(blocking))) + " 条阻塞问题：")
        for issue in blocking[:8]:
            refs = ", ".join(getattr(issue, "designators", None) or [])
            lines.append(f"- [{issue.level}] {rule_title(issue.rule)} {refs}：{issue.message}")
    return "\n".join(lines)
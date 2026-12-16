"""可配置规则包：把团队/课程/项目的验收口径写进 JSON，离线也能复现。

用法：
- 内置 ``strict``：面向小批量打样的严格工程规范（只读 BOM 字段，不依赖网络）；
- 自定义 JSON 文件：``easybom audit xxx.csv --rule-pack my-rules.json``。

规则包里的每条规则只做“确定性字段判断”，不会猜测参数或替代料；命中的问题
在报告里以 ``pack:<包名>:<规则名>`` 作为规则键，级别由规则包自己声明。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List

from .model import BomItem, base_category
from .rules import AuditIssue

_LEVELS = ("Error", "Warning", "Info")
_FIELD_GETTERS = {
    "mpn": lambda it: it.mpn,
    "supplier_pn": lambda it: it.supplier_pn,
    "manufacturer": lambda it: it.manufacturer,
    "footprint": lambda it: it.footprint,
    "value": lambda it: it.value or it.comment,
    "category": lambda it: it.category,
    "alternative": lambda it: it.alternative,
    "quantity": lambda it: "" if it.quantity is None else str(it.quantity),
}
_FIELD_LABELS = {
    "mpn": "制造商料号",
    "supplier_pn": "供应商料号/立创编号",
    "manufacturer": "制造商",
    "footprint": "封装",
    "value": "参数值",
    "category": "器件分类",
    "alternative": "替代料",
    "quantity": "数量",
}


def builtin_packs() -> Dict[str, Dict[str, Any]]:
    """内置规则包（故意保守：只要求明确缺项，不对具体选型做推断）。"""
    return {
        "strict": {
            "name": "strict",
            "label": "工程严格包（小批量打样推荐）",
            "version": "1.0",
            "rules": [
                {
                    "id": "chip_needs_mpn",
                    "title": "芯片必须有完整料号",
                    "level": "Warning",
                    "category": ["芯片", "集成电路", "IC", "单片机", "MCU", "电源芯片", "稳压器", "运算放大器"],
                    "require": ["mpn"],
                    "message": "芯片类器件 {designator} 缺少制造商料号，打样时容易买错型号或买到翻新料。",
                    "suggestion": "补完整订货号（含封装/温度等级后缀）；若只是通用件，至少补立创编号。",
                },
                {
                    "id": "connector_needs_key",
                    "title": "连接器必须有可采购编号",
                    "level": "Warning",
                    "category": ["连接器", "连接器/排针", "连接器/接口"],
                    "require": ["purchase_key"],
                    "message": "连接器 {designator} 既无制造商料号也无立创编号，采购只能按描述猜型号。",
                    "suggestion": "补制造商料号或立创 C 编号；排针/端子要确认间距与位数。",
                },
                {
                    "id": "inductor_needs_value",
                    "title": "电感必须有感值参数字样",
                    "level": "Warning",
                    "category": "电感",
                    "require_desc_regex": r"\d+(?:\.\d+)?\s*(?:[munp]?H|亨)",
                    "message": "电感 {designator} 描述中未看到感值（如 4.7uH / 10uH），无法核对选型。",
                    "suggestion": "补充感值、额定电流/饱和电流与封装，或直接补完整料号。",
                },
                {
                    "id": "electrolytic_needs_voltage",
                    "title": "电解/钽电容必须标耐压",
                    "level": "Warning",
                    "category": ["电解电容", "钽电容"],
                    "require_desc_regex": r"\d+(?:\.\d+)?\s*V",
                    "message": "电解/钽电容 {designator} 未标额定电压，极性电容选错耐压有鼓包/击穿风险。",
                    "suggestion": "补额定电压（如 25V/50V）、容值、尺寸与极性标记。",
                },
                {
                    "id": "diode_needs_voltage",
                    "title": "二极管/TVS 需标耐压与电流",
                    "level": "Info",
                    "category": ["二极管", "TVS/ESD 保护管", "肖特基二极管", "稳压二极管"],
                    "require_desc_regex": r"\d+(?:\.\d+)?\s*(?:V|A)",
                    "message": "二极管/TVS {designator} 描述中未见耐压或电流参数，替代选型前需要核对。",
                    "suggestion": "补反向耐压、正向电流/功率与封装，或补完整料号。",
                },
                {
                    "id": "no_suspicious_quantity",
                    "title": "单行数量异常偏大提醒",
                    "level": "Info",
                    "max_quantity": 5000,
                    "message": "物料 {designator} 单行数量 {quantity} 明显大于常见打样用量，请确认没有把整盘数量填进 BOM。",
                    "suggestion": "核对 EDA 导出的数量列是否被误填为包装数量或库存数量。",
                },
                {
                    "id": "designator_prefix_connector",
                    "title": "连接器位号建议用 J/P/CN",
                    "level": "Info",
                    "category": ["连接器", "连接器/排针", "连接器/接口"],
                    "designator_prefix_regex": r"^(?:J|P|CN|CON|XS|XP)",
                    "message": "连接器 {designator} 的位号前缀不是常见的 J/P/CN，评审时不易识别。",
                    "suggestion": "非强制；如需统一规范可改位号前缀，并在改版说明中记录。",
                },
            ],
        }
    }


class RulePackError(ValueError):
    """规则包文件格式错误时抛出，给用户可读原因。"""


def load_rule_pack(spec: Any) -> Dict[str, Any]:
    """按名称或路径加载规则包；``spec`` 为空返回空包。"""
    if not spec:
        return {"name": "", "label": "默认规则", "rules": []}
    default_name = "custom"
    if isinstance(spec, dict):
        # 页面导入或 API 直接传规则包对象
        data = spec
    else:
        text = str(spec).strip()
        packs = builtin_packs()
        if text in packs:
            return packs[text]
        if text.startswith("{"):
            # 直接传 JSON 文本也允许，省掉临时文件
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise RulePackError(f"规则包不是合法 JSON：{exc}") from exc
        else:
            path = Path(text).expanduser()
            if not path.exists():
                raise RulePackError(f"找不到规则包：{text}（可用内置：{', '.join(packs)}；也可以传 JSON 文件路径）")
            default_name = path.stem
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                raise RulePackError(f"规则包不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise RulePackError("规则包 JSON 顶层应为 {\"name\": ..., \"rules\": [...]}")
    name = str(data.get("name") or default_name)
    rules: List[Dict[str, Any]] = []
    for index, raw in enumerate(data.get("rules") or [], start=1):
        if not isinstance(raw, dict):
            raise RulePackError(f"第 {index} 条规则应为对象")
        rule = dict(raw)
        rule.setdefault("id", f"rule_{index}")
        rule.setdefault("title", str(rule["id"]))
        rule.setdefault("level", "Warning")
        if rule["level"] not in _LEVELS:
            raise RulePackError(f"第 {index} 条规则 level 只能是 Error/Warning/Info")
        for regex_key in ("require_desc_regex", "designator_prefix_regex", "forbid_regex"):
            if regex_key in rule:
                try:
                    re.compile(str(rule[regex_key]))
                except re.error as exc:
                    raise RulePackError(f"第 {index} 条规则 {regex_key} 正则非法：{exc}") from exc
        rules.append(rule)
    return {"name": name, "label": str(data.get("label") or name), "version": str(data.get("version") or "1.0"), "rules": rules}


def describe_pack(spec: Any) -> Dict[str, Any]:
    """给 API/页面用的规则包摘要（不暴露内部正则细节也可以，但展示规则名便于理解）。"""
    pack = load_rule_pack(spec)
    return {
        "name": pack.get("name") or "",
        "label": pack.get("label") or "默认规则",
        "version": pack.get("version") or "",
        "rules": [{"id": r.get("id"), "title": r.get("title"), "level": r.get("level")} for r in pack.get("rules") or []],
    }


def _matches_category(item: BomItem, wanted: Any) -> bool:
    if not wanted:
        return True
    values = [wanted] if isinstance(wanted, str) else list(wanted)
    cat = (item.category or "").strip()
    base = base_category(cat) if cat else ""
    text = f"{item.comment} {item.value} {item.footprint}"
    for target in values:
        target = str(target).strip()
        if not target:
            continue
        if cat == target or base == target or base_category(target) == base and base:
            return True
        if target in text:
            return True
    return False


def _has_required(item: BomItem, field: str) -> bool:
    if field == "purchase_key":
        return bool((item.mpn or "").strip() or (item.supplier_pn or "").strip())
    getter = _FIELD_GETTERS.get(field)
    if not getter:
        return True
    return bool(str(getter(item) or "").strip())


def audit_with_pack(items: List[BomItem], spec: Any) -> List[AuditIssue]:
    """按规则包逐行检查，返回 AuditIssue 列表（不改动默认 25 条规则的结果）。"""
    pack = load_rule_pack(spec)
    issues: List[AuditIssue] = []
    pack_name = pack.get("name") or "custom"
    for raw_rule in pack.get("rules") or []:
        rule_id = str(raw_rule.get("id") or "rule")
        title = str(raw_rule.get("title") or rule_id)
        level = str(raw_rule.get("level") or "Warning")
        rule_key = f"pack:{pack_name}:{title}"
        skip_dnp = raw_rule.get("exclude_dnp", True)
        for item in items:
            if skip_dnp and item.assembly_status in {"dnp", "optional"}:
                continue
            if not _matches_category(item, raw_rule.get("category")):
                continue
            hit = False
            detail = ""
            for field in raw_rule.get("require") or []:
                if not _has_required(item, str(field)):
                    hit = True
                    detail = _FIELD_LABELS.get(str(field), str(field))
                    break
            if not hit and raw_rule.get("require_desc_regex"):
                desc = f"{item.comment} {item.value} {item.alternative} {item.mpn} {item.footprint}"
                if not re.search(str(raw_rule["require_desc_regex"]), desc, re.IGNORECASE):
                    hit = True
            if not hit and raw_rule.get("designator_prefix_regex"):
                pattern = str(raw_rule["designator_prefix_regex"])
                refs = item.designators or [""]
                if refs and not all(re.search(pattern, ref, re.IGNORECASE) for ref in refs):
                    hit = True
            if not hit and raw_rule.get("forbid_regex"):
                field_name = str(raw_rule.get("forbid_field") or "mpn")
                getter = _FIELD_GETTERS.get(field_name)
                value = str(getter(item) or "") if getter else ""
                if value and re.search(str(raw_rule["forbid_regex"]), value, re.IGNORECASE):
                    hit = True
            if not hit and raw_rule.get("max_quantity") is not None and item.quantity is not None:
                try:
                    if float(item.quantity) > float(raw_rule["max_quantity"]):
                        hit = True
                except (TypeError, ValueError):
                    pass
            if not hit and raw_rule.get("min_quantity") is not None and item.quantity is not None:
                try:
                    if float(item.quantity) < float(raw_rule["min_quantity"]):
                        hit = True
                except (TypeError, ValueError):
                    pass
            if not hit:
                continue
            refs = list(item.designators or [])
            fmt = {
                "designator": ", ".join(refs) or "—",
                "field": detail or "字段",
                "value": item.value or item.comment or "—",
                "category": item.category or "—",
                "quantity": "" if item.quantity is None else f"{item.quantity:g}",
                "mpn": item.mpn or "—",
            }
            message = str(raw_rule.get("message") or f"{title}：{{designator}} 不符合规则包要求。").format(**fmt)
            suggestion = str(raw_rule.get("suggestion") or "按规则包要求补充或核对后重新导出 BOM。").format(**fmt)
            issues.append(AuditIssue(
                level=level,
                rule=rule_key,
                designators=refs,
                message=message,
                suggestion=suggestion,
                source_file=item.source_file,
                row_number=item.row_number,
            ))
    return issues

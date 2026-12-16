"""可控缺陷注入器（演示用，可复现）。

用途
----
真实开源工程本身不一定带缺陷。为保证审计案例可复现，**原始 BOM 保持不变**，
本脚本读取原始 XLSX，在副本上按既定方案注入少量可控缺陷，并生成一份注入清单
（manifest），逐条记录命中规则、目标位号、改动前后内容和注入原因。

边界
----
- 注入只发生在脚本生成的副本上，不回写原始 `cases/openhardware/*.xlsx`；
- 缺陷类型一一对应 `easybom/rules.py` 中已有的离线规则，不引入规则外的“预设结果”；
- 生成的副本与清单默认落在 `output/defects/`（已被 .gitignore 忽略），仓库只保留
  可复现脚本与原始案例。

用法
----
    python tools/inject_defects.py cases/openhardware/board1_16_xxx.xlsx output/defects
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from openpyxl import load_workbook

# 平台 BOM 表头（与 cases/openhardware/README.md 记录一致）
COL_ID = "ID"
COL_NAME = "Name"
COL_DESIGNATOR = "Designator"
COL_FOOTPRINT = "Footprint"
COL_QUANTITY = "Quantity"
COL_MPN = "Manufacturer Part"
COL_MANUFACTURER = "Manufacturer"
COL_SUPPLIER = "Supplier"
COL_SUPPLIER_PN = "Supplier Part"
COL_VALUE = "Value"  # 平台原表没有，需要演示参数不一致时由脚本补列
COL_CATEGORY = "分类"
COL_ALTERNATIVE = "替代料"
COL_ASSEMBLY_STATUS = "装配状态"
# 平台原表没有、按注入方案需要才补到表尾的列（EasyBOM 表头别名都能识别）
EXTRA_COLUMNS = (COL_VALUE, COL_ASSEMBLY_STATUS, COL_ALTERNATIVE, COL_CATEGORY)

# 规则级别映射，与 easybom/rules.py 的分级保持一致，仅用于清单标注
RULE_LEVEL: Dict[str, str] = {
    "duplicate_designator": "Error",
    "quantity_invalid": "Error",
    "missing_purchase_info": "Error",
    "unresolved_placeholder": "Warning",
    "missing_manufacturer_pn": "Info",
    "purchase_key_missing": "Warning",
    "missing_footprint": "Warning",
    "missing_value": "Warning",
    "comment_value_mismatch": "Warning",
    "designator_gap": "Info",
    "quantity_ref_mismatch": "Warning",
    "quantity_unparseable": "Warning",
    "mpn_conflict": "Warning",
    "footprint_category_mismatch": "Warning",
    "invalid_designator": "Warning",
    "missing_supplier_pn": "Info",
    "missing_category": "Info",
    "designator_prefix_mismatch": "Info",
    "duplicate_part_row": "Info",
    "zero_qty_unmarked": "Warning",
    "dnp_marked": "Info",
    "alternative_missing_condition": "Warning",
    "param_spec_missing": "Info",
    "polarity_note_missing": "Info",
    "mpn_series_only": "Warning",
    # 供应链类：仅在接入数据源（--catalog）时才会命中，离线审计不产生
    "part_not_found": "Warning",
    "part_lifecycle_risk": "Warning",
    "stock_insufficient": "Warning",
    "single_source": "Warning",
    "footprint_supplier_mismatch": "Warning",
    "moq_below": "Info",
    "price_missing": "Info",
    "rohs_risk": "Warning",
}


def _split_refs(text: Any) -> List[str]:
    """拆分位号单元格，兼容逗号/空格分隔。"""
    if text is None:
        return []
    return [part.strip() for part in str(text).replace(" ", ",").split(",") if part.strip()]


def _join_refs(refs: List[str]) -> str:
    return ", ".join(refs)


# ---------------------------------------------------------------------------
# 缺陷注入方案
# ---------------------------------------------------------------------------
# 每条方案：
#   target  该行任意一个位号，用于定位行；
#   rule    对应 rules.py 中的规则名（清单标注级别）；
#   action  append_ref / remove_ref / clear_field / set_field / set_value；
#   field   操作的列名；
#   value   写入值（append/set/set_value 时使用）；
#   reason  注入原因，写进 manifest，便于在日记中逐条对照。
PLANS: Dict[str, List[Dict[str, Any]]] = {
    "board1": [
        {
            "target": "U5",
            "rule": "duplicate_designator",
            "action": "append_ref",
            "field": COL_DESIGNATOR,
            "value": "U1",
            "reason": "U5 行并入已存在的 U1，演示重复位号，模拟贴片重复投料。",
        },
        {
            "target": "C4",
            "rule": "quantity_invalid",
            "action": "set_field",
            "field": COL_QUANTITY,
            "value": -1,
            "reason": "把用量改为负数，演示非法数量被 Error 命中；零数量另由未标注状态规则单独识别。",
        },
        {
            "target": "U6",
            "rule": "unresolved_placeholder",
            "action": "set_field",
            "field": COL_MPN,
            "value": "{Manufacturer Part!}",
            "reason": "制造商料号保留 EDA 未回填的占位标记，演示占位料号识别。",
        },
        {
            "target": "BAT1",
            "rule": "missing_manufacturer_pn",
            "action": "clear_field",
            "field": COL_MPN,
            "reason": "清空制造商料号（保留型号与供应商料号），演示缺制造商料号告警。",
        },
        {
            "target": "H1",
            "rule": "missing_footprint",
            "action": "clear_field",
            "field": COL_FOOTPRINT,
            "reason": "清空封装，演示缺封装告警，避免装配核对出错。",
        },
        {
            "target": "R1",
            "rule": "comment_value_mismatch",
            "action": "set_value",
            "field": COL_VALUE,
            "value": "4.7kΩ",
            "reason": "新增 Value 列并填 4.7kΩ，与 Name(10kΩ) 不一致，演示参数填写错位。",
        },
        {
            "target": "SW1",
            "rule": "missing_supplier_pn",
            "action": "clear_field",
            "field": COL_SUPPLIER_PN,
            "reason": "该行保留制造商料号，仅清空供应商料号，演示下单前仍需人工核对商城编号的 Info 提示。",
        },
        {
            "target": "R1",
            "rule": "designator_gap",
            "action": "remove_ref",
            "field": COL_DESIGNATOR,
            "value": "R3",
            "reason": "从电阻行移除中间编号 R3（而非最大编号），制造 R 系列跳号，演示删除器件后未改位号/漏料告警。",
        },
        {
            "target": "U4",
            "rule": "missing_value",
            "action": "clear_field",
            "field": COL_NAME,
            "reason": "该行保留制造商料号，仅清空名称/型号，演示参数值为空告警且不触发无法采购的 Error。",
        },
        {
            "target": "U3",
            "rule": "missing_purchase_info",
            "action": "clear_field",
            "field": COL_SUPPLIER_PN,
            "reason": "配合下一条清空名称，使该行料号/供应商料号/参数/名称四者全空，演示无法采购核对的 Error。",
        },
        {
            "target": "U3",
            "rule": "missing_purchase_info",
            "action": "clear_field",
            "field": COL_NAME,
            "reason": "清空名称/型号后，该行采购信息四字段全空，命中 missing_purchase_info。",
        },
        {
            "target": "SCREW1",
            "rule": "missing_category",
            "action": "set_ref",
            "field": COL_DESIGNATOR,
            "value": "Z9",
            "reason": "改用未登记前缀 Z，名称/封装改为中性杂项描述，使分类推断失败，演示未识别分类的 Info 提示。",
        },
        {
            "target": "SCREW1",
            "rule": "missing_category",
            "action": "set_field",
            "field": COL_NAME,
            "value": "MISC-01",
            "reason": "去掉螺丝/支架等可识别关键词，保留非空名称，避免连带触发缺参数值告警。",
        },
        {
            "target": "SCREW1",
            "rule": "missing_category",
            "action": "set_field",
            "field": COL_FOOTPRINT,
            "value": "MISC-01",
            "reason": "封装改为中性描述，保留非空封装，避免连带触发缺封装告警。",
        },
        {
            "target": "H2",
            "rule": "mpn_series_only",
            "action": "set_field",
            "field": COL_MPN,
            "value": "HDR",
            "reason": "料号只填纯字母系列名 HDR，没有完整订货号后缀，演示按系列名采购的 Warning。",
        },
        {
            "target": "MIC1",
            "rule": "zero_qty_unmarked",
            "action": "set_field",
            "field": COL_QUANTITY,
            "value": 0,
            "reason": "数量改为 0 且未标注 DNP/选装，演示无法判断漏贴/禁贴/填错的 Warning。",
        },
    ],
    "board2": [
        {
            "target": "R7",
            "rule": "quantity_ref_mismatch",
            "action": "set_field",
            "field": COL_QUANTITY,
            "value": 3,
            "reason": "该行有 4 个位号，把数量改为 3，演示采购数量与位号个数不一致。",
        },
        {
            "target": "C3",
            "rule": "duplicate_part_row",
            "action": "copy_row",
            "field": COL_DESIGNATOR,
            "value": "C70",
            "reason": "复制一行同料号、同封装，位号改为 C70，演示相同物料可合并为一行。",
        },
        {
            "target": "R1",
            "rule": "mpn_conflict",
            "action": "copy_row",
            "field": COL_DESIGNATOR,
            "value": "R80",
            "footprint": "C0603",
            "reason": "复制电阻行却把封装改成电容封装族，演示同一料号挂到不同封装的冲突。",
        },
        {
            "target": "C4",
            "rule": "designator_prefix_mismatch",
            "action": "set_ref",
            "field": COL_DESIGNATOR,
            "value": "U9",
            "reason": "电容参数却改用 U（集成电路）前缀，演示位号前缀与器件类别不符。",
        },
        {
            "target": "U5",
            "rule": "invalid_designator",
            "action": "set_ref",
            "field": COL_DESIGNATOR,
            "value": "U-5",
            "reason": "位号含连字符，不符合字母前缀加数字的规范，演示非法位号告警。",
        },
        {
            "target": "U1",
            "rule": "purchase_key_missing",
            "action": "clear_field",
            "field": COL_MPN,
            "reason": "清空制造商料号（下一步同步清空供应商料号），只留型号名称，演示没有任何可采购料号的 Warning。",
        },
        {
            "target": "U1",
            "rule": "purchase_key_missing",
            "action": "clear_field",
            "field": COL_SUPPLIER_PN,
            "reason": "配合清空制造商料号，使该行两个采购料号字段都为空，只凭型号名称无法直接采购核对。",
        },
        {
            "target": "R2",
            "rule": "param_spec_missing",
            "action": "clear_field",
            "field": COL_MPN,
            "reason": "清空制造商料号、保留供应商料号与普通阻值名称 232kΩ，缺少精度/功率等关键参数，演示参数规格不完整的 Info。",
        },
    ],
    "board3": [
        {
            "target": "R1",
            "rule": "duplicate_part_row",
            "action": "copy_row",
            "field": COL_DESIGNATOR,
            "value": "R200",
            "reason": "复制一行同料号、同封装，位号改为 R200，演示相同物料可合并。",
        },
        {
            "target": "R3",
            "rule": "quantity_ref_mismatch",
            "action": "set_field",
            "field": COL_QUANTITY,
            "value": 2,
            "reason": "该行有 3 个位号，数量改为 2，演示数量与位号个数不一致。",
        },
        {
            "target": "TP2",
            "rule": "missing_purchase_info",
            "action": "clear_field",
            "field": COL_NAME,
            "reason": "该行料号与供应商料号本就为空，清空名称后四字段全空，演示无法采购核对。",
        },
        {
            "target": "R5",
            "rule": "quantity_unparseable",
            "action": "set_field",
            "field": COL_QUANTITY,
            "value": "3只",
            "reason": "数量列填了中文单位「只」，解析不出纯数字，演示数量无法识别 Warning（区别于真正留空）。",
        },
        {
            "target": "R7",
            "rule": "dnp_marked",
            "action": "set_field",
            "field": COL_ASSEMBLY_STATUS,
            "value": "DNP",
            "reason": "装配状态标为 DNP（补临时列），演示不贴装器件计数与 Info 提醒。",
        },
    ],
    "board4": [
        {
            "target": "X1",
            "rule": "invalid_designator",
            "action": "set_ref",
            "field": COL_DESIGNATOR,
            "value": "X-1",
            "reason": "位号含连字符，演示非法位号告警。",
        },
        {
            "target": "C3",
            "rule": "mpn_conflict",
            "action": "copy_row",
            "field": COL_DESIGNATOR,
            "value": "C70",
            "footprint": "R0603",
            "reason": "复制电容行却把封装改成电阻封装族，演示同料号不同封装的冲突。",
        },
        {
            "target": "R2",
            "rule": "designator_prefix_mismatch",
            "action": "set_ref",
            "field": COL_DESIGNATOR,
            "value": "U9",
            "reason": "电阻参数却改用 U 前缀，演示位号前缀与器件类别不符。",
        },
        {
            "target": "R1",
            "rule": "footprint_category_mismatch",
            "action": "set_field",
            "field": COL_FOOTPRINT,
            "value": "IND-4X4",
            "reason": "电阻行挂到电感封装族 IND-4X4（强信号封装），演示封装与器件类别矛盾，提示核对封装是否选错。",
        },
        {
            "target": "C82",
            "rule": "polarity_note_missing",
            "action": "set_field",
            "field": COL_NAME,
            "value": "10uF 电解电容",
            "reason": "名称加入「电解」使其被识别为有极性器件，但备注/名称/封装都没有极性标注，演示极性标注缺失的 Info。",
        },
    ],
    "board5": [
        {
            "target": "R12",
            "rule": "duplicate_part_row",
            "action": "copy_row",
            "field": COL_DESIGNATOR,
            "value": "R80",
            "reason": "复制一行同料号、同封装，位号改为 R80，演示相同物料可合并。",
        },
        {
            "target": "R14",
            "rule": "quantity_ref_mismatch",
            "action": "set_field",
            "field": COL_QUANTITY,
            "value": 7,
            "reason": "该行有 8 个位号，数量改为 7，演示数量与位号个数不一致。",
        },
        {
            "target": "CPU1",
            "rule": "missing_category",
            "action": "set_ref",
            "field": COL_DESIGNATOR,
            "value": "Z1",
            "reason": "改用未登记前缀 Z，演示分类推断失败的 Info 提示。",
        },
        {
            "target": "R790",
            "rule": "alternative_missing_condition",
            "action": "set_field",
            "field": COL_ALTERNATIVE,
            "value": "RC0402FR-0727KL",
            "reason": "补临时「替代料」列填入替代型号，但备注/名称/替代料都没写批准/适用条件，演示替代料缺条件的 Warning。",
        },
    ],
}


def _select_plan(source_name: str) -> List[Dict[str, Any]]:
    """按文件名选择注入方案；未匹配到专用方案时返回空方案（仅复制不注入）。"""
    for key, plan in PLANS.items():
        if key in source_name:
            return plan
    return []


def inject(source: Path, out_dir: Path, plan_name: Optional[str] = None) -> Dict[str, Any]:
    """读取原始 BOM，生成缺陷副本与注入清单，返回 manifest 字典。"""
    wb = load_workbook(source, data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(h) if h is not None else "" for h in rows[0]]

    def col_index(name: str) -> int:
        return headers.index(name) if name in headers else -1

    plan = PLANS[plan_name] if plan_name else _select_plan(source.name)
    used_fields = {str(e.get("field")) for e in plan}
    added_columns: List[str] = []

    # Value 列沿用旧行为补到表尾，供参数不一致演示使用
    if COL_VALUE not in headers:
        headers.append(COL_VALUE)
        ws.cell(row=1, column=len(headers), value=COL_VALUE)
        added_columns.append(COL_VALUE)
    # 替代料/装配状态等扩展列只在方案确实用到时补列，避免污染其他板的副本
    for extra in EXTRA_COLUMNS:
        if extra != COL_VALUE and extra in used_fields and extra not in headers:
            headers.append(extra)
            ws.cell(row=1, column=len(headers), value=extra)
            added_columns.append(extra)

    # 位号 -> 数据行号（Excel 行号，含表头），用于按位号定位
    ref_to_row: Dict[str, int] = {}
    for r_idx, raw in enumerate(rows[1:], start=2):
        refs = _split_refs(raw[col_index(COL_DESIGNATOR)])
        for ref in refs:
            ref_to_row.setdefault(ref, r_idx)

    manifest: Dict[str, Any] = {
        "source": source.name,
        "plan": plan_name or source.stem,
        "added_columns": added_columns,
        "items": [],
    }

    for entry in plan:
        src_row = ref_to_row.get(entry["target"])
        if src_row is None:
            raise ValueError(f"方案目标位号 {entry['target']} 在 {source.name} 中未找到")

        field = entry["field"]
        action = entry["action"]

        if action == "copy_row":
            # 复制源行到表尾，覆盖位号；可选覆盖封装，用于演示重复行/料号冲突。
            d_idx = col_index(COL_DESIGNATOR)
            new_row = ws.max_row + 1
            for c in range(1, len(headers) + 1):
                ws.cell(row=new_row, column=c).value = ws.cell(row=src_row, column=c).value
            ws.cell(row=new_row, column=d_idx + 1).value = entry["value"]
            # 新行只挂一个位号，数量置 1，避免沿用源行数量连带触发数量与位号数不符。
            q_idx = col_index(COL_QUANTITY)
            if q_idx >= 0:
                ws.cell(row=new_row, column=q_idx + 1).value = 1
            if entry.get("footprint"):
                fp_idx = col_index(COL_FOOTPRINT)
                ws.cell(row=new_row, column=fp_idx + 1).value = entry["footprint"]
            ref_to_row[entry["value"]] = new_row
            row_no = new_row
            before = ", ".join(_split_refs(ws.cell(row=src_row, column=d_idx + 1).value))
            after = entry["value"]
        else:
            row_no = src_row
            f_idx = col_index(field)
            if f_idx < 0:
                raise ValueError(f"列 {field} 在表头中不存在")
            before = ws.cell(row=row_no, column=f_idx + 1).value

            if action == "append_ref":
                refs = _split_refs(before)
                refs.append(entry["value"])
                after = _join_refs(refs)
            elif action == "remove_ref":
                refs = [r for r in _split_refs(before) if r != entry["value"]]
                after = _join_refs(refs)
            elif action == "clear_field":
                # openpyxl 的 cell(value=None) 不会清空已有值，必须直接写 .value 为空串
                after = ""
            elif action in {"set_field", "set_value", "set_ref"}:
                after = entry["value"]
            else:
                raise ValueError(f"未知注入动作：{action}")

            ws.cell(row=row_no, column=f_idx + 1).value = after

        manifest["items"].append({
            "level": RULE_LEVEL.get(entry["rule"], "Warning"),
            "rule": entry["rule"],
            "target": entry["target"],
            "row": row_no,
            "field": field,
            "before": before,
            "after": after,
            "reason": entry["reason"],
        })

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = source.stem + "__defects"
    xlsx_out = out_dir / f"{stem}.xlsx"
    manifest_out = out_dir / f"{stem}.manifest.json"

    wb.save(xlsx_out)
    manifest["output_xlsx"] = xlsx_out.name
    manifest_out.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="在 BOM 副本上注入可控缺陷")
    parser.add_argument("source", help="原始 BOM XLSX")
    parser.add_argument("out_dir", help="副本与清单输出目录")
    parser.add_argument("--plan", help="指定方案名（默认按文件名匹配）")
    args = parser.parse_args(argv)

    manifest = inject(Path(args.source), Path(args.out_dir), args.plan)
    print(f"已生成缺陷副本：{manifest['output_xlsx']}")
    print(f"注入缺陷 {len(manifest['items'])} 条：")
    for item in manifest["items"]:
        print(f"  [{item['level']}] {item['rule']} <- {item['target']}（行 {item['row']}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

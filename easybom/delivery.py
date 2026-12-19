"""v0.6.6 生产交付中心：生成与校验生产交付 ZIP（对齐规划文档目录）。

交付 ZIP 根目录为 `EasyBOM_<工程>_<变体>/`，内部结构：
- 00_交付说明/README.html、检查状态.json、未完成检查清单.csv（内部包另有内部审核记录.json）
- 01_BOM/BOM_原始.csv、BOM_修订.csv、DNP及选装清单.csv
- 02_贴片装配/CPL.csv、贴片一致性报告.html、装配差异.csv
- 03_采购/采购清单.csv、供应链风险.csv、参数核对结果.csv
  （内部包：参考价格明细.csv；对外包：价格说明.txt）
- 04_审计报告/BOM审计报告.html、参数核对报告.html、多源一致性报告.html、综合审计报告.pdf
- 05_工程变更/修复记录.json、变更摘要.csv、版本对比报告.html
- 06_证据/evidence.json、verification.json（内部包另有内部证据完整.json）
- manifest.json / SHA256SUMS.txt

交付包分两种模式：
- production 对外生产交付包：不包含内部参考价格、成本明细、内部审核记录、完整证据链；
- internal 内部工程完整包：额外保留参考价格明细、内部审核记录与完整证据链。
"""
from __future__ import annotations

from dataclasses import replace as _dataclass_replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import csv
import hashlib
import html as _html
import io
import json
import re
import zipfile

from .consistency import check_consistency, consistency_html, parse_cpl, parse_cpl_bytes, parse_pcb_export
from .cpl import _normalize_unit, classify_bom_item, snapshot_validation_brief, snapshot_validation_summary
from .model import BomItem
from .preflight import preflight_bom
from .pdf_report import build_preflight_pdf
from .report_html import build_audit_html, build_diff_html
from .diff import diff_items
from .fixplan import build_fix_plan, fix_change_record
from .rules import audit_items, summarize_issues

PACKAGE_SCHEMA_VERSION = "1.1"
PACKAGE_MODES = ("production", "internal")
MANIFEST_NAME = "manifest.json"
SUMS_NAME = "SHA256SUMS.txt"
ROOT_PREFIX = "EasyBOM_"

# 对外生产交付包中禁止出现的内部文件/关键词（package-check 会强制校验）
RESTRICTED_PRODUCTION_MARKERS = (
    "参考价格",
    "参考价",
    "内部审核记录",
    "内部证据",
    "供应链报价",
    "采购历史",
)

_MISSING_CPL_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>贴片一致性报告 — 未提供 CPL</title></head><body>
<h1>贴片一致性报告</h1><p>本次交付包未提供 CPL 坐标文件，无法执行贴片一致性核对。</p>
<p>缺失数据不会被当作通过；请在补充 CPL 后重新生成交付包。</p></body></html>"""


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_name(value: str, fallback: str = "Project") -> str:
    text = _clean(value) or fallback
    text = re.sub(r'[\\/:*?"<>|\s]+', "_", text)
    text = re.sub(r"_+", "_", text).strip("._")
    return text[:48] or fallback


def _root_folder(project_name: str, variant: str) -> str:
    project = _clean(project_name) or "Project"
    base = project if project.lower().startswith("easybom") else "EasyBOM_" + project
    variant_part = _clean(variant) or "Standard"
    return _safe_name(f"{base}_{variant_part}", "EasyBOM_Project")


def _csv_bytes(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(list(headers))
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue().encode("utf-8-sig")


def _items_csv(items: Sequence[BomItem], *, include_price: bool = False) -> bytes:
    headers = ["位号", "值", "封装", "制造商", "制造商料号", "供应商料号", "数量", "分类", "装配状态"]
    if include_price:
        headers.append("单价")
    rows = []
    for it in items:
        row = [
            " ".join(it.designators or []), it.value or "", it.footprint or "",
            it.manufacturer or "", it.mpn or "", it.supplier_pn or "",
            "" if it.quantity is None else f"{float(it.quantity):g}",
            it.category or "", it.assembly_status or "",
        ]
        if include_price:
            row.append("" if it.unit_price is None else f"{float(it.unit_price):g}")
        rows.append(row)
    return _csv_bytes(headers, rows)


_SENSITIVE_FIELD_TOKENS = (
    "price", "cost", "quote", "currency", "unitprice", "linetotal", "referencetotal",
    # v0.6.7 复核修复：中文表头常写“参考价/成本价/售价”等简称，必须全部覆盖
    "参考价格", "参考价", "参考单价", "价格", "成本价", "成本", "售价", "物料价",
    "单价", "报价", "采购价", "采购单价", "采购历史", "金额", "小计", "总价",
    "币种", "内部成本", "供应商报价", "含税单价", "未税单价",
)


def _is_sensitive_field(name: Any) -> bool:
    text = _clean(name).lower()
    compact = re.sub(r"[\s_\-./()（）\[\]]+", "", text)
    return any(token in compact for token in _SENSITIVE_FIELD_TOKENS)


def _strip_sensitive_fields(obj: Any) -> Any:
    """生产包结构化数据脱敏：按字段名白名单边界移除成本/价格/报价字段。"""
    if isinstance(obj, dict):
        return {
            k: _strip_sensitive_fields(v)
            for k, v in obj.items()
            if not _is_sensitive_field(k)
        }
    if isinstance(obj, list):
        return [_strip_sensitive_fields(v) for v in obj]
    return obj


# v0.6.7 二次复核修复：自由文本备注可能夹带“采购价 0.03”“参考价: ￥0.05”等报价信息，
# 仅按敏感表头筛列会漏掉；这里对文本中的“敏感词 + 数值”模式做兜底脱敏与包校验。
_SENSITIVE_TEXT_RE = re.compile(
    r"(?i)(?:采购历史|采购价|采购单价|采购成本|参考价格|参考价|参考单价|成本价|成本|"
    r"售价|物料价|单价|价格|报价|含税单价|未税单价|unit\s*price|line\s*total|"
    r"unit_price|price|cost|quote|procurement\s*history)"
    r"\s*(?:[:：=]|为|是)?\s*(?:[¥￥$]\s*)?\d+(?:\.\d+)?"
)


def _sensitive_text_hits(text: Any) -> List[str]:
    """返回文本中疑似价格/采购信息的命中片段（供整包泄漏检查使用）。"""
    return [m.group(0) for m in _SENSITIVE_TEXT_RE.finditer(str(text or ""))]


def _scrub_sensitive_text(value: Any) -> str:
    """对自由文本中的价格/采购信息做兜底脱敏；不改变正文中无数字的免责声明文案。"""
    text = str(value if value is not None else "")
    if not text:
        return text
    return _SENSITIVE_TEXT_RE.sub("[已脱敏]", text)


def _scrub_sensitive_text_tree(node: Any) -> Any:
    """递归清理结构化数据中的自由文本字段。"""
    if isinstance(node, dict):
        return {k: _scrub_sensitive_text_tree(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_scrub_sensitive_text_tree(v) for v in node]
    if isinstance(node, str):
        return _scrub_sensitive_text(node)
    return node


# 自由文本列名（备注/描述一类）；对外生产包不能把这些列的原文带进报告、JSON 或 PDF
_FREE_TEXT_KEY_RE = re.compile(
    r"备注|注释|说明|描述|comment|remark|note|description|memo", re.I
)
_REMARK_PLACEHOLDER = "（内部备注已脱敏）"

# 任务 05：字段级脱敏时受保护的生产物料字段。备注可能恰好等于正常 MPN、型号子串、
# 阻容参数值（10k/100nF 等），无差别全局字符串替换会把交付包里的正常生产信息改坏。
# 这些字段（及其列表元素）保持原样，只清洗自由文本/说明性字段。
_REMARK_PROTECTED_KEYS = {
    "designator", "designators", "ref", "refs", "reference", "referencedesignator",
    "mpn", "manufacturer", "mfr", "manufacturerpartnumber",
    "supplierpn", "supplierpartnumber", "lcsc", "lcscpart", "supplier",
    "footprint", "package", "value", "category", "family", "assemblystatus",
    "quantity", "quantityraw", "unitprice", "unit",
    "expected", "actual", "required", "normalized", "raw", "parameter", "parameterkey",
    "bomversion", "workingversionid", "versionid", "sha256", "hash",
    "sourcebomhash", "sourcecataloghash", "verificationid", "auditid", "projectid",
}


def _remark_key_compact(key: Any) -> str:
    return re.sub(r"[\s_\-./()（）\[\]]+", "", str(key or "").lower())


def _is_remark_protected_key(key: Any) -> bool:
    compact = _remark_key_compact(key)
    return compact in _REMARK_PROTECTED_KEYS


def _remark_secrets(items: Sequence[BomItem]) -> List[str]:
    """收集 BOM 自由文本备注原文（含 <6 字短备注、中文短备注与多物料相同备注）。

    这里不再按长度过滤：短备注只在“备注/说明/消息”等非生产字段中做边界匹配替换，
    受保护的物料字段（型号、参数值、位号、封装等）不会被改动。
    """
    values: set[str] = set()
    for it in items or []:
        comment = _clean(getattr(it, "comment", ""))
        if comment:
            values.add(comment)
        raw = getattr(it, "raw", None) or {}
        for key, val in raw.items():
            if _FREE_TEXT_KEY_RE.search(str(key)):
                text = _clean(val)
                if text:
                    values.add(text)
    # 长的先替换，避免短串先命中把长串切碎
    return sorted(values, key=len, reverse=True)


def _scrub_remarks(value: Any, secrets: Sequence[str]) -> str:
    """在非生产字段文本中按 token 边界替换备注原文。

    边界约束避免把备注 ``RC0603`` 命中到正常型号 ``RC0603-10K`` 中间；完整出现
    的备注原文仍会替换为占位符。中文短备注在引号/标点/空格分隔处同样可替换。
    """
    text = str(value if value is not None else "")
    for secret in secrets:
        if not secret:
            continue
        pattern = re.compile(
            r"(?<![A-Za-z0-9_\-])" + re.escape(secret) + r"(?![A-Za-z0-9_\-])"
        )
        text = pattern.sub(_REMARK_PLACEHOLDER, text)
    return text


def _scrub_remarks_tree(node: Any, secrets: Sequence[str], *, protect: bool = False) -> Any:
    """字段级备注脱敏：递归清洗非受保护字段，正常生产参数字段保持原样。"""
    if not secrets:
        return node
    if isinstance(node, dict):
        out: Dict[str, Any] = {}
        for k, v in node.items():
            child_protect = _is_remark_protected_key(k)
            out[k] = _scrub_remarks_tree(v, secrets, protect=child_protect)
        return out
    if isinstance(node, list):
        return [_scrub_remarks_tree(v, secrets, protect=protect) for v in node]
    if isinstance(node, str):
        return node if protect else _scrub_remarks(node, secrets)
    return node


# 对外生产 BOM 中不保留自由文本备注/描述列，避免备注中的价格或采购历史外泄
_PRODUCTION_FREE_TEXT_BOM_HEADERS = {
    "comment", "comments", "remark", "remarks", "note", "notes",
    "description", "desc", "备注", "注释", "说明", "描述",
    "备注说明", "说明备注", "备注信息", "设计说明", "器件描述",
    "补充说明", "采购备注",
}


def _is_free_text_bom_header(name: Any) -> bool:
    """判断原始 BOM 表头是否为自由文本备注/描述列（对外生产包需剔除）。"""
    text = _clean(name).lower()
    compact = re.sub(r"[\s_\-./()（）\[\]]+", "", text)
    if not compact:
        return False
    if compact in _PRODUCTION_FREE_TEXT_BOM_HEADERS:
        return True
    return any(token in compact for token in ("备注", "注释", "comment", "remark"))


def _production_report_items(items: Sequence[BomItem]) -> List[BomItem]:
    """构造对外报告用物料副本：清空自由文本备注/替代料并清理其余文本字段。"""
    out: List[BomItem] = []
    for it in items:
        out.append(BomItem(
            designators=list(it.designators or []),
            comment="",
            value=_scrub_sensitive_text(it.value),
            footprint=_scrub_sensitive_text(it.footprint),
            manufacturer=_scrub_sensitive_text(it.manufacturer),
            mpn=_scrub_sensitive_text(it.mpn),
            supplier_pn=_scrub_sensitive_text(it.supplier_pn),
            quantity=it.quantity,
            quantity_raw=_scrub_sensitive_text(it.quantity_raw),
            category=_scrub_sensitive_text(it.category),
            unit_price=None,
            assembly_status=it.assembly_status,
            alternative="",
            source_file=it.source_file,
            row_number=it.row_number,
            raw={},
        ))
    return out


def _sanitize_bom_csv_text(bom_text: str) -> Tuple[bytes, bool]:
    """对外生产包用：移除原始 BOM 中的价格/成本/采购历史列及自由文本备注列。"""
    text = bom_text.lstrip("\ufeff")
    lines = text.splitlines()
    sample = next((line for line in lines if line.strip()), "")
    delimiter = "\t" if "\t" in sample else ","
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except Exception:
        return b"", False
    if not rows:
        return b"", False
    header = rows[0]
    keep_cols = [
        i for i, h in enumerate(header)
        if not _is_sensitive_field(h) and not _is_free_text_bom_header(h)
    ]
    changed = len(keep_cols) != len(header)
    out_rows = []
    for row in rows:
        new_row = []
        for i in keep_cols:
            cell = row[i] if i < len(row) else ""
            scrubbed = _scrub_sensitive_text(cell)
            if scrubbed != cell:
                changed = True
            new_row.append(scrubbed)
        out_rows.append(new_row)
    if not changed:
        return text.encode("utf-8-sig"), False
    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    for row in out_rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig"), True


def _raw_bom_bytes(bom_text: str, items: Sequence[BomItem], mode: str = "internal") -> bytes:
    if _clean(bom_text) and mode != "production":
        return bom_text.lstrip("\ufeff").encode("utf-8-sig")
    if _clean(bom_text) and mode == "production":
        sanitized, _ = _sanitize_bom_csv_text(bom_text)
        if sanitized:
            return sanitized
    return _items_csv(items)


def _production_bom_bytes(items: Sequence[BomItem]) -> bytes:
    """生产用 BOM_修订：剔除 DNP 与选装行（它们在 DNP及选装清单.csv 单独列出）。"""
    active = [it for it in items if (it.assembly_status or "").lower() not in {"dnp", "optional"}]
    return _items_csv(active)


def _dnp_rows(items: Sequence[BomItem]) -> bytes:
    rows = []
    for it in items:
        status = (it.assembly_status or "").lower()
        if status in {"dnp", "optional"}:
            rows.append([
                " ".join(it.designators or []), it.value or "", it.footprint or "",
                it.mpn or "", it.supplier_pn or "",
                "" if it.quantity is None else f"{float(it.quantity):g}",
                "DNP（不贴装）" if status == "dnp" else "选装（按装配变体）",
            ])
    return _csv_bytes(["位号", "值", "封装", "制造商料号", "供应商料号", "数量", "类型"], rows)


def _num_out(value: Any) -> str:
    """CPL 数值输出：None 保持空值，0/负数/小数原样保留且不丢精度。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, (int, float)):
        if value == 0:
            return "0"
        return format(float(value), ".10g")
    text = _clean(value)
    return text


def _cpl_bytes(cpl: Any) -> Optional[bytes]:
    if cpl is None:
        return None
    rows = getattr(cpl, "rows", None) or []
    # 导出前再次归一单位写法，避免 in/inch 等别名写成不同表头导致回读不一致
    x_unit = _normalize_unit(getattr(cpl, "x_unit", "")) or _clean(getattr(cpl, "x_unit", ""))
    y_unit = _normalize_unit(getattr(cpl, "y_unit", "")) or _clean(getattr(cpl, "y_unit", ""))
    x_header = f"Mid X ({x_unit})" if x_unit else "Mid X"
    y_header = f"Mid Y ({y_unit})" if y_unit else "Mid Y"
    headers = ["Designator", x_header, y_header, "Layer", "Rotation", "Footprint"]
    out_rows = []
    for row in rows:
        # 统一以 CplRow 的 x/y/package 为准；兼容旧对象/测试夹具的 mid_x/mid_y/footprint
        x = getattr(row, "x", None)
        if x is None and hasattr(row, "mid_x"):
            x = getattr(row, "mid_x")
        y = getattr(row, "y", None)
        if y is None and hasattr(row, "mid_y"):
            y = getattr(row, "mid_y")
        package = getattr(row, "package", None)
        if package in (None, "") and hasattr(row, "footprint"):
            package = getattr(row, "footprint")
        out_rows.append([
            _clean(getattr(row, "designator", "")),
            _num_out(x),
            _num_out(y),
            _clean(getattr(row, "layer", "")),
            _num_out(getattr(row, "rotation", None)),
            _clean(package),
        ])
    return _csv_bytes(headers, out_rows)


def _validate_cpl_export(original: Any, exported: bytes,
                         excluded_designators: Optional[set] = None) -> Dict[str, Any]:
    """导出后回读 CPL，逐项核对位号/坐标/层别/角度/封装，防止静默丢字段。

    v0.6.7 第四轮评审任务 02：凡进入生产 CPL 的记录，X 和 Y 必须同时存在且为有限合法数值。
    0、负数、小数都是合法值；空值不能当作 0；单轴空、双轴空、非法文本一律阻断。
    ``excluded_designators`` 是 BOM 中明确标为 DNP/选装/手焊/结构件的位号：
    它们本来就不参与贴装，不因缺少坐标误阻断合法任务；但若给出了坐标仍按正常一致性核对。
    """
    errors: List[str] = []
    excluded = {_clean(x).upper() for x in (excluded_designators or set()) if _clean(x)}
    original_rows = list(getattr(original, "rows", None) or [])
    try:
        parsed = parse_cpl_bytes(exported, "CPL.csv")
    except Exception as exc:
        return {"ok": False, "errors": [f"导出 CPL 回读失败：{exc}"],
                "originalRows": len(original_rows), "exportedRows": 0}
    exported_rows = list(parsed.rows or [])
    if len(original_rows) != len(exported_rows):
        errors.append(f"CPL 行数不一致：原始 {len(original_rows)}，导出 {len(exported_rows)}")
    def _close(a: Any, b: Any) -> bool:
        if a is None and b is None:
            return True
        if a is None or b is None:
            return False
        try:
            return abs(float(a) - float(b)) <= max(1e-9, abs(float(a)) * 1e-9)
        except (TypeError, ValueError):
            return str(a) == str(b)
    for idx, (src, dst) in enumerate(zip(original_rows, exported_rows), start=1):
        ref = _clean(getattr(src, "designator", ""))
        if _clean(getattr(dst, "designator", "")) != ref:
            errors.append(f"第 {idx} 行位号不一致：{ref} -> {getattr(dst, 'designator', '')}")
            continue
        # 任务 02：生产 CPL 强制坐标完整性。此前“整行 X/Y 都为空”被保留导出（只靠一致性检查报错），
    # 现改为：只要不是 BOM 明确排除的 DNP/非贴装位号，X/Y 任一为空/非法/单轴缺失都阻断；
    # 0、负数、小数是合法坐标，不在此阻断。
        src_x = getattr(src, "x", None)
        src_y = getattr(src, "y", None)
        coord_error = str(getattr(src, "coord_error", "") or "")
        is_excluded = ref.upper() in excluded
        axis_missing = []
        if src_x is None:
            axis_missing.append("X")
        if src_y is None:
            axis_missing.append("Y")
        if not is_excluded and (coord_error or axis_missing):
            if coord_error:
                detail = coord_error
            elif len(axis_missing) == 2:
                detail = "X 和 Y 都为空（空值不能当作 0）"
            else:
                detail = f"{axis_missing[0]} 轴为空（生产 CPL 要求 X、Y 同时存在）"
            errors.append(f"{ref} 的坐标不完整，不能生成生产 CPL：{detail}")
            continue
        if not is_excluded:
            for axis_name, val in (("X", src_x), ("Y", src_y)):
                if isinstance(val, float) and not (val == val and abs(val) != float("inf")):
                    errors.append(f"{ref} 的 {axis_name} 坐标不是有限合法数值：{val!r}")
        if not _close(getattr(src, "x", None), getattr(dst, "x", None)):
            errors.append(f"{ref} 的 X 坐标不一致")
        if not _close(getattr(src, "y", None), getattr(dst, "y", None)):
            errors.append(f"{ref} 的 Y 坐标不一致")
        if not is_excluded and (getattr(dst, "x", None) is None or getattr(dst, "y", None) is None
                                or getattr(dst, "coord_error", "")):
            errors.append(f"{ref} 导出回读后 X/Y 坐标缺失或非法（导出不能丢坐标）")
        if _clean(getattr(src, "layer", "")) != _clean(getattr(dst, "layer", "")):
            errors.append(f"{ref} 的层别不一致")
        if not _close(getattr(src, "rotation", None), getattr(dst, "rotation", None)):
            errors.append(f"{ref} 的旋转角度不一致")
        src_pkg = getattr(src, "package", "")
        if src_pkg in (None, "") and hasattr(src, "footprint"):
            src_pkg = getattr(src, "footprint")
        if _clean(src_pkg) != _clean(getattr(dst, "package", "")):
            errors.append(f"{ref} 的封装不一致")
    # 单位必须明确且按原样保留：既不能丢单位，也不能接受“表头/单元格都没写单位”的输入。
    # 这是 v0.6.7 真机验收后的明确交付策略：解析/一致性检查仍可读取无单位文件用于诊断，
    # 但生成交付包时单位不明确一律拒绝，避免贴片厂按错误量纲生产。
    def _check_unit(axis: str, original_value: Any, exported_value: Any) -> None:
        orig_raw = _clean(original_value)
        exp_raw = _clean(exported_value)
        orig_unit = _normalize_unit(orig_raw) or orig_raw
        exp_unit = _normalize_unit(exp_raw) or exp_raw
        if not orig_unit:
            errors.append(f"CPL {axis} 坐标单位未确认（表头与单元格均无单位），不能通过交付校验")
        elif not exp_unit:
            errors.append(f"CPL {axis} 坐标单位缺失：原始为 {orig_unit}，导出后未保留")
        elif orig_unit != exp_unit:
            errors.append(f"CPL {axis} 坐标单位未按原始声明保留：原始 {orig_unit}，导出 {exp_unit}")
    _check_unit("X", getattr(original, "x_unit", ""), getattr(parsed, "x_unit", ""))
    _check_unit("Y", getattr(original, "y_unit", ""), getattr(parsed, "y_unit", ""))
    # 任务 E：X/Y 两轴单位都明确但彼此不同（如 X=mm、Y=mil）时，不做静默换算，
    # 也不允许把这份坐标当作生产 CPL 交付——贴片厂按单一量纲读表会整体错位。
    if getattr(original, "axis_unit_conflict", False) or getattr(parsed, "axis_unit_conflict", False):
        errors.append(
            getattr(original, "unit_message", "")
            or "CPL X/Y 两轴单位不一致，不能作为生产交付坐标；请统一单位后重新导出。"
        )
    return {"ok": not errors, "errors": errors,
            "originalRows": len(original_rows), "exportedRows": len(exported_rows)}


def _unfinished_csv(preflight: Dict[str, Any]) -> bytes:
    rows = []
    for chk in preflight.get("checklist") or []:
        if chk.get("status") == "passed":
            continue
        rows.append([
            chk.get("key") or "", chk.get("label") or "", "是" if chk.get("required") else "否",
            chk.get("status") or "", chk.get("issueCount") or 0, chk.get("message") or "",
        ])
    if not rows:
        rows.append(["", "", "", "passed", 0, "所有检查项均已通过"])
    return _csv_bytes(["key", "检查项", "必需", "状态", "问题数", "说明"], rows)


def _procurement_list_csv(items: Sequence[BomItem]) -> bytes:
    return _items_csv(items, include_price=False)


def _procurement_findings_csv(verify_result: Optional[Dict[str, Any]]) -> bytes:
    headers = ["级别", "规则", "位号", "参数", "设计要求", "目录值", "说明"]
    rows = []
    for f in (verify_result or {}).get("findings") or []:
        rows.append([
            f.get("level") or "", f.get("rule") or "",
            " ".join(f.get("designators") or []), f.get("parameter") or "",
            f.get("required") or "", f.get("actual") or "", f.get("message") or "",
        ])
    return _csv_bytes(headers, rows)


def _supply_risk_csv(supply: Optional[Dict[str, Any]]) -> bytes:
    headers = ["风险类型", "数量", "说明"]
    rows: List[List[Any]] = []
    if not (supply and supply.get("enabled")):
        rows.append(["未执行供应链查询", "", "本次交付未启用或未提供供应链结果，供应链风险未核对"])
        return _csv_bytes(headers, rows)
    cov = supply.get("coverage") if isinstance(supply.get("coverage"), dict) else {}
    mapping = [
        ("unchecked", "尚未查询料号", "供应链尚未核对的料号数量"),
        ("failed", "查询失败", "供应链查询失败、已跳过不误报的料号数量"),
        ("notFound", "查无此料", "供应链查询未命中料号"),
        ("skippedByQuota", "额度受限跳过", "受查询额度限制尚未核对的料号数量"),
    ]
    for key, label, note in mapping:
        try:
            cnt = int(cov.get(key) or 0)
        except (TypeError, ValueError):
            cnt = 0
        if cnt > 0:
            rows.append([label, cnt, note])
    if not rows:
        rows.append(["无已知供应链风险", 0, _clean(supply.get("status")) or "供应链核对未发现未查询/失败/查无此料"])
    return _csv_bytes(headers, rows)


def _price_detail_csv(items: Sequence[BomItem], supply: Optional[Dict[str, Any]], boards: int = 1) -> bytes:
    headers = ["位号", "制造商料号", "供应商料号", "数量", "参考单价", "参考小计", "币种", "备注"]
    quotes = dict((supply or {}).get("quotes") or {}) if isinstance(supply, dict) else {}
    rows = []
    for it in items:
        key = ""
        for cand in (it.supplier_pn, it.mpn):
            if cand and cand.strip().upper() in quotes:
                key = cand.strip().upper()
                break
        quote = quotes.get(key) if key else None
        price = None
        if isinstance(quote, dict):
            try:
                price = float(quote.get("price")) if quote.get("price") is not None else None
            except (TypeError, ValueError):
                price = None
        qty = float(it.quantity or 0) * max(1, int(boards or 1))
        subtotal = round(price * qty, 4) if price is not None else ""
        rows.append([
            " ".join(it.designators or []), it.mpn or "", it.supplier_pn or "",
            f"{qty:g}", "" if price is None else f"{price:g}", subtotal, "CNY",
            "参考估算，未含运费/税费/损耗，以供应商页面为准" if price is not None else "未取得参考报价",
        ])
    return _csv_bytes(headers, rows)


def _parameter_report_html(verify_result: Optional[Dict[str, Any]]) -> str:
    if verify_result is None:
        return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>参数核对报告 — 未提供目录</title></head><body>
<h1>参数核对报告</h1><p>本次交付未提供参数目录或未执行采购参数核对，参数真实性未核对。</p>
<p>缺失检查不会被当作通过；请在补充参数目录后重新生成交付包。</p></body></html>"""
    from .verify import verification_html
    return verification_html(verify_result)


def _simple_note_html(title: str, message: str) -> str:
    return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\"><title>"
            + _html.escape(title) + "</title></head><body><h1>" + _html.escape(title)
            + "</h1><p>" + _html.escape(message) + "</p></body></html>")


def _consistency_issue_rows(consistency_result: Dict[str, Any], *, cpl_only: bool = False) -> List[List[Any]]:
    rows: List[List[Any]] = []
    cpl_rules = {"pcb_missing_in_cpl", "cpl_missing_in_pcb", "pcb_cpl_side_mismatch"}
    for f in consistency_result.get("issues") or []:
        if cpl_only and not (f.get("rule") in cpl_rules or f.get("column") == "cpl" or f.get("source") == "cpl"):
            continue
        rows.append([
            f.get("level") or "", f.get("rule") or "",
            " ".join(f.get("designators") or []), f.get("message") or "",
            f.get("suggestion") or "",
        ])
    return rows


def _build_fix_record_preview(items: Sequence[BomItem], audit_issues: Sequence[Any], bom_name: str) -> Dict[str, Any]:
    plan = build_fix_plan(list(items), list(audit_issues))
    rec = fix_change_record(list(items), plan, source=bom_name)
    rec["generatedFromAudit"] = True
    rec["status"] = "preview"
    rec["note"] = (
        "本记录由交付包根据当前 BOM 与审计规则自动生成，属于修复建议预览，尚未应用到工程；"
        "如需作为企业批量生产的已批准变更记录，请先应用修复或显式提供 changeRecord。"
        + " " + str(rec.get("note") or "")
    )
    return rec


def _change_summary_csv(fix_record: Dict[str, Any]) -> bytes:
    headers = [
        "change_id", "designator", "row", "field", "before", "after",
        "rule", "rule_title", "risk_level", "apply_status", "message",
    ]
    rows = []
    for ch in fix_record.get("changes") or []:
        if not isinstance(ch, dict):
            continue
        rows.append([
            ch.get("change_id") or ch.get("changeId") or "", ch.get("designator") or "",
            ch.get("row") or "", ch.get("field") or "", ch.get("before") or "",
            ch.get("after") or "", ch.get("rule_id") or ch.get("rule") or "",
            ch.get("rule_title") or ch.get("ruleTitle") or "", ch.get("risk_level") or "",
            ch.get("apply_status") or "", ch.get("message") or "",
        ])
    return _csv_bytes(headers, rows)


def _diff_report_html(
    previous_items: Optional[Sequence[BomItem]],
    items: Sequence[BomItem],
    previous_name: str,
    current_name: str,
) -> str:
    if not previous_items:
        return _simple_note_html(
            "版本对比报告",
            "本次未提供上一版本 BOM，未执行版本对比；当前 BOM 作为独立版本交付。",
        )
    result = diff_items(list(previous_items), list(items))
    return build_diff_html(result, previous_name or "上一版本 BOM", current_name or "当前版本 BOM")


def _sanitize_estimate_like(node: Any) -> Any:
    """递归替换所有成本估算明细（顶层 estimate 与 checklist.details 同源）。"""
    if isinstance(node, dict):
        keys = {str(k) for k in node.keys()}
        looks_estimate = bool(
            {"pricedRows", "totalRows"} <= keys
            or "referenceTotal" in keys
            or {"unitPrice", "lineTotal"} & keys
            or "unpricedDesignators" in keys
        )
        if looks_estimate:
            return {
                "excluded": "对外生产交付包不包含内部参考价格与成本明细",
                "pricedRows": node.get("pricedRows"),
                "totalRows": node.get("totalRows"),
            }
        return {k: _sanitize_estimate_like(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_sanitize_estimate_like(v) for v in node]
    return node


def _sanitized_preflight(preflight: Dict[str, Any], mode: str) -> Dict[str, Any]:
    """对外生产包中移除内部价格/成本估算明细，只保留状态与检查结论。

    同时处理顶层 ``estimate`` 与 ``checklist[].details`` 里的同源成本数据，
    并对所有残留的成本/价格字段做结构化剥离，不依赖页面/模板自行忽略。
    """
    data = json.loads(json.dumps(preflight, ensure_ascii=False))
    if mode != "production":
        return data
    data = _sanitize_estimate_like(data)
    data = _strip_sensitive_fields(data)
    # 成本估算检查项在对外包中统一改为脱敏提示，不保留“参考单价/估算金额”等内部口径文案
    for chk in data.get("checklist") or []:
        if isinstance(chk, dict) and chk.get("key") == "estimate":
            chk["message"] = "对外生产交付包不包含内部参考价格与成本估算明细"
    # v0.6.7 二次复核修复：预检消息可能引用 BOM 备注原文，对外包统一清理其中的价格/采购文本
    return _scrub_sensitive_text_tree(data)


def _sanitized_verification(verify_result: Optional[Dict[str, Any]], mode: str) -> Dict[str, Any]:
    if verify_result is None:
        return {"available": False, "note": "未提供参数目录或采购参数核对结果"}
    if mode == "internal":
        return {"available": True, **verify_result}
    # 对外包只保留核对结论与问题，不下发完整来源证据链
    catalog = verify_result.get("catalog") or {}
    return _scrub_sensitive_text_tree(_strip_sensitive_fields({
        "available": True,
        "verificationId": verify_result.get("verificationId") or "",
        "auditId": verify_result.get("auditId") or "",
        "sourceBomHash": verify_result.get("sourceBomHash") or "",
        "sourceCatalogHash": verify_result.get("sourceCatalogHash") or "",
        "rulesetVersion": verify_result.get("rulesetVersion") or "",
        "catalog": {
            "name": catalog.get("name") or "",
            "entries": catalog.get("entries"),
            "importReport": catalog.get("importReport") or {},
        },
        "summary": verify_result.get("summary") or {},
        "coverage": verify_result.get("coverage") or [],
        "parameterChecks": verify_result.get("parameterChecks") or [],
        "rules": verify_result.get("rules") or [],
        "findings": verify_result.get("findings") or [],
        "items": verify_result.get("items") or [],
        "note": "对外生产交付包不包含完整采购来源证据链；完整内容仅在内部工程完整包提供。",
    }))


def _readme_html(
    preflight: Dict[str, Any],
    *,
    mode: str,
    files: Sequence[str],
    manifest_meta: Dict[str, Any],
) -> str:
    c = preflight.get("conclusion") or {}
    status = preflight.get("status") or c.get("status") or ""
    color = {"PASS": "#047857", "REVIEW": "#b45309", "BLOCKED": "#b91c1c", "INCOMPLETE": "#475569"}.get(status, "#475569")
    file_rows = "".join("<li><code>" + _html.escape(p) + "</code></li>" for p in files)
    mode_label = "对外生产交付包" if mode == "production" else "内部工程完整包"
    excluded = ""
    if mode == "production":
        excluded = ("<p><b>对外生产交付包已排除：</b>内部参考价格明细、成本估算明细、内部审核记录、"
                    "供应链完整报价与内部证据链、采购历史；<code>01_BOM/BOM_原始.csv</code> 已按允许导出字段"
                    "生成脱敏副本（详见 <code>01_BOM/BOM_原始_脱敏说明.txt</code>）。如需内部归档请生成内部工程完整包。</p>")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>EasyBOM 交付说明</title>
<style>body{{font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;margin:24px;color:#1f2328;line-height:1.6}}
table{{border-collapse:collapse;width:100%;margin:10px 0}}th,td{{border:1px solid #d0d7de;padding:6px 9px;text-align:left;font-size:13px}}
th{{background:#f6f8fa}}.badge{{display:inline-block;padding:3px 10px;border-radius:12px;color:#fff;background:{color};font-weight:600}}
code{{background:#f6f8fa;padding:1px 5px;border-radius:4px}}@media print{{body{{margin:10mm}}}}</style></head><body>
<h1>EasyBOM 交付说明</h1>
<p><b>交付包类型：</b>{_html.escape(mode_label)}（<code>{_html.escape(mode)}</code>）</p>
<p><b>工程：</b>{_html.escape(str(preflight.get('projectName') or '—'))} · <b>交付场景：</b>{_html.escape(str(preflight.get('profileLabel') or preflight.get('profile') or ''))} · <b>变体/修订：</b>{_html.escape(str(preflight.get('variant') or '—'))} / {_html.escape(str(preflight.get('revision') or '—'))}</p>
<p><b>打样前检查状态：</b><span class="badge">{_html.escape(status)}</span> {_html.escape(str(preflight.get('summary') or ''))}</p>
<p><b>检查进度：</b>已完成必需检查 {c.get('completedRequired', 0)} / {c.get('totalRequired', 0)}；同时存在状态：{_html.escape(', '.join(c.get('states') or []))}</p>
<p><b>生成时间：</b>{_html.escape(str(manifest_meta.get('generatedAt') or ''))} · <b>EasyBOM：</b>v{_html.escape(str(manifest_meta.get('toolVersion') or ''))}</p>
{excluded}
<h2>目录结构</h2><ul>{file_rows}</ul>
<h2>结论范围</h2>
<p style="color:#57606a;font-size:12px">{_html.escape(str(preflight.get('disclaimer') or ''))}</p>
</body></html>"""


def build_delivery_zip(
    preflight: Dict[str, Any],
    items: Sequence[BomItem],
    *,
    bom_text: str = "",
    bom_name: str = "",
    snapshot: Optional[Dict[str, Any]] = None,
    cpl: Any = None,
    verify_result: Optional[Dict[str, Any]] = None,
    supply: Optional[Dict[str, Any]] = None,
    pcb_export: Optional[Dict[str, Any]] = None,
    source_meta: Optional[Dict[str, Any]] = None,
    mode: str = "production",
    boards: int = 1,
    rule_pack: str = "",
    fix_record: Optional[Dict[str, Any]] = None,
    previous_items: Optional[Sequence[BomItem]] = None,
    previous_bom_name: str = "",
    bom_version: Optional[Dict[str, Any]] = None,
) -> Tuple[bytes, Dict[str, Any]]:
    """生成交付 ZIP 字节与 manifest 摘要。"""
    if mode not in PACKAGE_MODES:
        raise ValueError(f"未知的交付包类型：{mode}（可选：{', '.join(PACKAGE_MODES)}）")
    from . import __version__

    items_list = list(items)
    # v0.6.7 二次复核修复：对外生产包的报告/BOM 展示使用去掉自由文本备注的副本，
    # 逻辑计算仍沿用原始 items，避免备注里的价格文本经 HTML/PDF/JSON 泄漏。
    report_items = items_list if mode == "internal" else _production_report_items(items_list)
    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 重新计算审计问题并只过滤“有效豁免”（invalid 豁免必须保留原始阻塞问题）
    raw_audit_issues = audit_items(items_list, rule_pack=rule_pack)
    waived_ids = {
        x.get("findingId") for x in (preflight.get("waivedAuditIssues") or [])
        if x.get("findingId") and x.get("waiverValid") is True
    }
    from .preflight import finding_id_for_issue
    audit_issues = [x for x in raw_audit_issues if finding_id_for_issue(x) not in waived_ids]
    audit_counts = summarize_issues(audit_issues)

    # 重新计算完整多源一致性结果，使报告/PDF/证据不依赖页面回传的精简摘要
    consistency_profile = (preflight.get("profileConfig") or {}).get("consistencyProfile") or "personal"
    consistency_result = check_consistency(
        items_list, snapshot, cpl, verify_result,
        source_meta=source_meta,
        profile=consistency_profile,
        variant=_clean(preflight.get("variant")),
        revision=_clean(preflight.get("revision")),
        bom_name=bom_name,
        pcb_export=pcb_export,
    )
    report_consistency = (
        consistency_result if mode == "internal"
        else _scrub_sensitive_text_tree(consistency_result)
    )
    # 对外生产包：备注原文可能被审计问题消息引用（如 comment_value_mismatch），
    # 必须在生成 JSON / HTML / PDF 之前整段替换，否则内部备注会随报告外泄。
    remark_secrets = [] if mode == "internal" else _remark_secrets(items_list)
    if remark_secrets:
        report_consistency = _scrub_remarks_tree(report_consistency, remark_secrets)

    files: Dict[str, bytes] = {}

    # 对外包统一使用脱敏后的检查状态与参数核对结果生成各类报告，避免 HTML/PDF 间接带出内部价格字段
    report_preflight = preflight if mode == "internal" else _sanitized_preflight(preflight, mode)
    if remark_secrets:
        report_preflight = _scrub_remarks_tree(report_preflight, remark_secrets)
    report_verify = verify_result if mode == "internal" else _sanitized_verification(verify_result, mode)
    if remark_secrets:
        # 任务 05：参数证据也按字段级脱敏，但 mpn/expected/actual/value 等正常生产字段受保护
        report_verify = _scrub_remarks_tree(report_verify, remark_secrets)
    # 审计问题消息可能引用备注原文，对外包需同步清理自由文本价格/采购信息与备注原文
    audit_issues_report = audit_issues if mode == "internal" else [
        _dataclass_replace(
            issue,
            message=_scrub_remarks(_scrub_sensitive_text(issue.message), remark_secrets),
            suggestion=_scrub_remarks(_scrub_sensitive_text(issue.suggestion), remark_secrets),
        )
        for issue in audit_issues
    ]

    # 00_交付说明
    files["00_交付说明/未完成检查清单.csv"] = _unfinished_csv(report_preflight)
    files["00_交付说明/检查状态.json"] = json.dumps(
        report_preflight, ensure_ascii=False, indent=2
    ).encode("utf-8")

    # 01_BOM（对外包中的原始 BOM 为脱敏副本，不得原样带出价格/成本列）
    files["01_BOM/BOM_原始.csv"] = _raw_bom_bytes(bom_text, items_list, mode)
    if mode == "production":
        files["01_BOM/BOM_原始_脱敏说明.txt"] = (
            "对外生产交付包中的 BOM_原始.csv 为脱敏副本：已移除内部价格、成本、报价、"
            "采购历史及币种相关列，并剔除备注/注释/描述等自由文本列；脱离自由文本后的残余敏感价格文本"
            "也会被清理。器件位号、参数值、封装、料号、数量等生产信息保持原样。"
        ).encode("utf-8")
    files["01_BOM/BOM_修订.csv"] = _production_bom_bytes(report_items)
    files["01_BOM/DNP及选装清单.csv"] = _dnp_rows(report_items)

    # 02_贴片装配
    # 任务 02：BOM 明确排除的非 SMT 位号（DNP/选装/手焊/测试点结构件/0 数量）不因缺坐标误阻断；
    # 其余应贴 SMT 位号进入生产 CPL 时 X/Y 必须同时存在且为有限合法数值。
    excluded_designators = {
        str(ref).upper()
        for it in items_list if classify_bom_item(it) != "smt"
        for ref in (it.designators or [])
    }
    cpl_bytes = _cpl_bytes(cpl)
    cpl_sha256 = _sha256_bytes(cpl_bytes) if cpl_bytes is not None else ""
    cpl_validation: Dict[str, Any] = {"present": cpl is not None, "ok": True, "errors": []}
    snapshot_validation = consistency_result.get("cplSnapshotValidation") or snapshot_validation_summary({})
    if cpl_bytes is not None:
        cpl_validation = _validate_cpl_export(cpl, cpl_bytes, excluded_designators=excluded_designators)
        if not cpl_validation.get("ok"):
            raise ValueError(
                "CPL 导出回读校验失败，不能将交付包标记为完整成功：" +
                "；".join(cpl_validation.get("errors") or [])
            )
        # 任务 01 / 第五轮 P0-02：正式生产包发现旧 CPL 与当前工程快照不一致时禁止交付；
        # 内部审计包（mode=internal）始终允许生成用于诊断，并在 manifest 标记 productionEligible=false。
        if mode == "production" and str(snapshot_validation.get("status") or "") == "FAILED":
            raise ValueError(
                "CPL 与工程快照坐标一致性校验失败（cplSnapshotValidation=FAILED），"
                "旧坐标不能作为生产资料交付：" + snapshot_validation_brief(snapshot_validation)
                + "；请在 EDA 中重新导出当前工程的 CPL 后再重新预检与打包。"
            )
    # 内部审计包（mode=internal）在任何状态都允许生成用于诊断；正式生产包统一走生产资格判断
    from .production_policy import evaluate_production_eligibility
    production_eligibility = evaluate_production_eligibility(
        preflight=preflight,
        snapshot_validation=snapshot_validation,
        cpl_present=cpl is not None,
        cpl_validation_ok=bool(cpl_validation.get("ok", True)),
        manual_review_approved=(preflight.get("manualReviewApproved") is True),
    )
    if mode == "production" and not production_eligibility.get("eligible"):
        reasons = list(production_eligibility.get("blockingReasons") or [])
        raise ValueError(
            "不满足正式生产交付条件，已拒绝生成生产交付包：" + "；".join(reasons[:6])
            + "。如仅需诊断/留档，可导出内部审计包（internal）。"
        )
    files["02_贴片装配/装配差异.csv"] = _csv_bytes(
        ["级别", "规则", "位号", "说明", "建议"],
        _consistency_issue_rows(report_consistency, cpl_only=True),
    )
    if cpl_bytes is not None:
        files["02_贴片装配/CPL.csv"] = cpl_bytes
        files["02_贴片装配/贴片一致性报告.html"] = consistency_html(report_consistency).encode("utf-8")
    else:
        files["02_贴片装配/贴片一致性报告.html"] = _MISSING_CPL_HTML.encode("utf-8")

    # 03_采购
    files["03_采购/采购清单.csv"] = _procurement_list_csv(report_items)
    files["03_采购/供应链风险.csv"] = _supply_risk_csv(supply)
    files["03_采购/参数核对结果.csv"] = _procurement_findings_csv(report_verify)
    if mode == "internal":
        files["03_采购/参考价格明细.csv"] = _price_detail_csv(items_list, supply, boards=boards)
    else:
        files["03_采购/价格说明.txt"] = (
            "对外生产交付包不包含内部参考价格明细、成本估算与采购历史；如需成本核算请生成内部工程完整包。"
        ).encode("utf-8")

    # 04_审计报告（含真正 PDF）
    try:
        audit_html = build_audit_html(
            report_items, audit_issues_report, source_name=bom_name or preflight.get("projectName") or "",
            supply_status=_clean((supply or {}).get("status")), skip_ai=True,
        )
    except Exception:
        audit_html = _simple_note_html("BOM 审计报告", "BOM 审计报告生成失败，请查看 00_交付说明/检查状态.json。")
    files["04_审计报告/BOM审计报告.html"] = audit_html.encode("utf-8")
    files["04_审计报告/参数核对报告.html"] = _parameter_report_html(report_verify).encode("utf-8")
    files["04_审计报告/多源一致性报告.html"] = consistency_html(report_consistency).encode("utf-8")
    pdf_bytes = build_preflight_pdf(
        report_preflight,
        mode=mode,
        consistency_result=report_consistency,
        verify_result=report_verify,
        project_name=report_preflight.get("projectName") or bom_name or "",
        bom_name=bom_name,
        variant=report_preflight.get("variant") or "",
        revision=report_preflight.get("revision") or "",
        generated_at=report_preflight.get("generatedAt") or generated_at,
    )
    files["04_审计报告/综合审计报告.pdf"] = pdf_bytes

    # 05_工程变更
    if isinstance(fix_record, dict):
        change_record = dict(fix_record)
    else:
        change_record = _build_fix_record_preview(items_list, raw_audit_issues, bom_name)
    if mode == "production":
        change_record = _scrub_sensitive_text_tree(_strip_sensitive_fields(change_record))
        if remark_secrets:
            change_record = _scrub_remarks_tree(change_record, remark_secrets)
    files["05_工程变更/修复记录.json"] = json.dumps(change_record, ensure_ascii=False, indent=2).encode("utf-8")
    files["05_工程变更/变更摘要.csv"] = _change_summary_csv(change_record)
    files["05_工程变更/版本对比报告.html"] = _diff_report_html(
        previous_items, report_items, previous_bom_name, bom_name or "当前版本 BOM"
    ).encode("utf-8")

    # 06_证据
    evidence: Dict[str, Any] = {
        "schemaVersion": PACKAGE_SCHEMA_VERSION,
        "packageMode": mode,
        "generatedAt": generated_at,
        "status": preflight.get("status"),
        "states": preflight.get("states") or [],
        "auditCounts": audit_counts,
        "waivedAuditIssues": preflight.get("waivedAuditIssues") or [],
        "consistencyCounts": consistency_result.get("counts") or {},
        "consistencyStatus": (consistency_result.get("conclusion") or {}).get("status") or "",
        "consistencyFailedRules": [r.get("rule") for r in consistency_result.get("failedRules") or []],
        # 任务 01：独立记录 CPL↔快照坐标校验结果（PASSED / FAILED / UNVERIFIED / NOT_APPLICABLE）
        "cplSnapshotValidation": snapshot_validation,
        # 第五轮 P1-03/T11：绑定实际交付 CPL 文件哈希，独立检查器可发现“验证后换文件”
        "cplSha256": cpl_sha256,
        "productionEligible": bool(mode == "production" and production_eligibility.get("eligible")),
        "productionEligibility": production_eligibility,
        "packagePurpose": "production" if mode == "production" else "internal_audit",
        "verification": {
            "available": verify_result is not None,
            "verificationId": (verify_result or {}).get("verificationId", "") if verify_result else "",
            "summary": (verify_result or {}).get("summary") or {} if verify_result else {},
            "findingCount": len((verify_result or {}).get("findings") or []) if verify_result else 0,
        },
        "checks": [
            {"key": c.get("key"), "status": c.get("status"), "required": c.get("required"),
             "message": c.get("message")}
            for c in preflight.get("checklist") or []
        ],
        "changeRecord": {
            "status": change_record.get("status") or "",
            "transactionId": change_record.get("transaction_id") or change_record.get("transactionId") or "",
            "changeCount": len(change_record.get("changes") or []),
            "generatedFromAudit": bool(change_record.get("generatedFromAudit")),
        },
        "approved": preflight.get("approved") or {},
        "waivers": preflight.get("waivers") or {},
    }
    if mode == "internal":
        evidence["consistency"] = consistency_result
        evidence["verificationFull"] = verify_result
        evidence["preflightFull"] = preflight
        evidence["sourceMeta"] = source_meta or {}
    else:
        evidence = _scrub_sensitive_text_tree(_strip_sensitive_fields(evidence))
    files["06_证据/evidence.json"] = json.dumps(evidence, ensure_ascii=False, indent=2).encode("utf-8")
    files["06_证据/verification.json"] = json.dumps(
        _sanitized_verification(verify_result, mode), ensure_ascii=False, indent=2
    ).encode("utf-8")

    if mode == "internal":
        internal_record = {
            "generatedAt": generated_at,
            "mode": mode,
            "preflight": preflight,
            "supply": supply or {},
            "sourceMeta": source_meta or {},
            "auditCounts": audit_counts,
            "changeRecord": change_record,
            "note": "内部工程完整包包含内部参考价格、供应链报价、完整审核记录与证据链，请勿直接外发工厂。",
        }
        files["00_交付说明/内部审核记录.json"] = json.dumps(
            internal_record, ensure_ascii=False, indent=2
        ).encode("utf-8")
        files["06_证据/内部证据完整.json"] = json.dumps(
            {"preflight": preflight, "consistency": consistency_result, "verification": verify_result,
             "supply": supply or {}, "changeRecord": change_record},
            ensure_ascii=False, indent=2,
        ).encode("utf-8")

    # README 展示完整文件列表（含 manifest / SHA256SUMS），生成后再计算最终摘要
    manifest_meta = {"generatedAt": generated_at, "toolVersion": __version__}
    files["00_交付说明/README.html"] = _readme_html(
        report_preflight, mode=mode,
        files=sorted(files) + [MANIFEST_NAME, SUMS_NAME],
        manifest_meta=manifest_meta,
    ).encode("utf-8")

    file_entries = []
    for path in sorted(files):
        data = files[path]
        file_entries.append({"path": path, "size": len(data), "sha256": _sha256_bytes(data)})

    project_name = preflight.get("projectName") or bom_name or "Project"
    variant = preflight.get("variant") or ""
    root_folder = _root_folder(project_name, variant)
    manifest = {
        "schemaVersion": PACKAGE_SCHEMA_VERSION,
        "layout": "doc-v0.6.5",
        "generator": "EasyBOM",
        "toolVersion": __version__,
        "packageMode": mode,
        "generatedAt": generated_at,
        "rootFolder": root_folder,
        "project": {
            "name": project_name,
            "variant": variant,
            "revision": preflight.get("revision") or "",
        },
        "profile": preflight.get("profile") or "",
        "profileLabel": preflight.get("profileLabel") or "",
        "status": preflight.get("status") or "",
        "states": preflight.get("states") or [],
        "summary": preflight.get("summary") or "",
        "counts": {
            "files": len(file_entries) + 2,
            "payloadFiles": len(file_entries),
            "bomRows": len(items_list),
            "bomLines": len(items_list),
            "checks": len(preflight.get("checklist") or []),
            "failedChecks": sum(1 for c in preflight.get("checklist") or [] if c.get("status") == "failed"),
            "missingChecks": len(preflight.get("missingChecks") or []),
        },
        "files": file_entries,
        "cplValidation": cpl_validation,
        # 任务 01：与 cplValidation（导出回读）并列的独立快照坐标校验结果，不混用布尔语义
        "cplSnapshotValidation": snapshot_validation,
        # 第五轮 P1-03/T11：实际导出 CPL 的 SHA256；回读时与包内 CPL 文件重新计算值比对
        "cplSha256": cpl_sha256,
        # P0-02：生产资格与交付任务类型写入 manifest，供 check_delivery_package 独立复核
        "deliveryTask": production_eligibility.get("deliveryTask") or "",
        "assemblyScope": production_eligibility.get("assemblyScope") or "",
        "requiresCoordinateValidation": bool(production_eligibility.get("requiresCoordinateValidation")),
        "productionEligible": bool(mode == "production" and production_eligibility.get("eligible")),
        "productionEligibility": production_eligibility,
        "productionBlockers": list(production_eligibility.get("blockingReasons") or []),
        "packagePurpose": "production" if mode == "production" else "internal_audit",
        "bomVersion": dict(bom_version or preflight.get("bomVersion") or {}),
        "excludedForProduction": sorted([
            "03_采购/参考价格明细.csv",
            "00_交付说明/内部审核记录.json",
            "06_证据/内部证据完整.json",
            "供应链报价/采购历史/用户配置",
        ]) if mode == "production" else [],
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

    # SHA256SUMS 覆盖除自身外的全部文件（含 manifest.json），路径相对根目录
    sums_lines = []
    for path in sorted(list(files) + [MANIFEST_NAME]):
        data = manifest_bytes if path == MANIFEST_NAME else files[path]
        sums_lines.append(f"{_sha256_bytes(data)}  {path}")
    sums_bytes = ("\n".join(sums_lines) + "\n").encode("utf-8")

    buf = io.BytesIO()
    prefix = root_folder + "/"
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(files):
            zf.writestr(prefix + path, files[path])
        zf.writestr(prefix + MANIFEST_NAME, manifest_bytes)
        zf.writestr(prefix + SUMS_NAME, sums_bytes)
    return buf.getvalue(), manifest


def _is_unsafe_zip_path(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return True
    normalized = name.replace("\\", "/")
    if ".." in normalized.split("/"):
        return True
    if ":" in normalized.split("/")[0]:
        return True
    return False


def _find_sensitive_json_paths(obj: Any, prefix: str = "$") -> List[str]:
    found: List[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            cur = f"{prefix}.{key}"
            if _is_sensitive_field(key):
                found.append(cur)
            found.extend(_find_sensitive_json_paths(value, cur))
    elif isinstance(obj, list):
        for idx, value in enumerate(obj):
            found.extend(_find_sensitive_json_paths(value, f"{prefix}[{idx}]"))
    return found


def _csv_header_sensitive_hits(data: bytes) -> List[str]:
    try:
        text = data.decode("utf-8-sig", "ignore")
        sample = next((line for line in text.splitlines() if line.strip()), "")
        delimiter = "\t" if "\t" in sample else ","
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except Exception:
        return []
    if not rows:
        return []
    return [str(h) for h in rows[0] if _is_sensitive_field(h)]


def check_delivery_package(zip_path: str | Path) -> Dict[str, Any]:
    """校验交付 ZIP 的目录结构、manifest、SHA256SUMS 与对外包脱敏约束。

    同时兼容 v0.6.5 的扁平结构（schema 1.0）与 v0.6.6 的根目录结构（schema 1.1）。
    """
    path = Path(zip_path)
    result: Dict[str, Any] = {
        "ok": False,
        "path": str(path),
        "packageMode": "",
        "schemaVersion": "",
        "layout": "",
        "rootFolder": "",
        "status": "",
        "project": {},
        "fileCount": 0,
        "checkedFiles": 0,
        "integrityOk": False,
        "productionEligible": False,
        "productionBlockers": [],
        "errors": [],
        "warnings": [],
    }
    if not path.exists():
        result["errors"].append(f"交付包不存在：{path}")
        return result
    try:
        zf = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        result["errors"].append(f"不是有效的 ZIP 文件：{exc}")
        return result
    with zf:
        infos = zf.infolist()
        files = [i for i in infos if not i.is_dir()]
        raw_names = [i.filename for i in files]
        result["fileCount"] = len(files)
        errors: List[str] = result["errors"]
        warnings: List[str] = result["warnings"]

        for name in raw_names:
            if _is_unsafe_zip_path(name):
                errors.append(f"检测到非法/越界路径：{name}")
        seen_raw = set()
        for name in raw_names:
            if name in seen_raw:
                errors.append(f"ZIP 内存在重复文件：{name}")
            seen_raw.add(name)

        # 识别根目录：新布局所有文件在单一根目录下且 manifest 位于其中
        prefix = ""
        if MANIFEST_NAME not in seen_raw:
            roots = {n.split("/", 1)[0] for n in raw_names if "/" in n}
            if len(roots) == 1:
                candidate = next(iter(roots))
                if f"{candidate}/{MANIFEST_NAME}" in seen_raw:
                    prefix = candidate + "/"
                    result["rootFolder"] = candidate
        rel_to_raw: Dict[str, str] = {}
        for n in raw_names:
            if prefix:
                if not n.startswith(prefix):
                    errors.append(f"文件不在声明的根目录 {prefix} 下：{n}")
                    continue
                rel = n[len(prefix):]
            else:
                rel = n
            if _is_unsafe_zip_path(rel):
                errors.append(f"检测到非法/相对越界路径：{rel}")
            rel_to_raw[rel] = n
        seen = set(rel_to_raw.keys())

        def read_rel(rel: str) -> bytes:
            return zf.read(rel_to_raw[rel])

        manifest_rel = MANIFEST_NAME
        sums_rel = SUMS_NAME
        if manifest_rel not in seen:
            errors.append("缺少 manifest.json")
            return result
        if sums_rel not in seen:
            errors.append("缺少 SHA256SUMS.txt")
            return result
        try:
            manifest = json.loads(read_rel(manifest_rel).decode("utf-8"))
        except Exception as exc:
            errors.append(f"manifest.json 解析失败：{exc}")
            return result
        schema = str(manifest.get("schemaVersion") or "")
        result["schemaVersion"] = schema
        result["layout"] = str(manifest.get("layout") or "")
        mode = manifest.get("packageMode") or ""
        result["packageMode"] = mode
        result["status"] = manifest.get("status") or ""
        result["project"] = manifest.get("project") or {}
        if manifest.get("schemaVersion") != PACKAGE_SCHEMA_VERSION:
            warnings.append(f"manifest schemaVersion 与当前校验器不一致：{manifest.get('schemaVersion')}")
        if manifest.get("rootFolder") and prefix and manifest.get("rootFolder") != result["rootFolder"]:
            errors.append(
                f"manifest.rootFolder 与 ZIP 根目录不一致：{manifest.get('rootFolder')} vs {result['rootFolder']}"
            )
        if mode not in PACKAGE_MODES:
            errors.append(f"manifest.packageMode 非法：{mode}")

        listed: Dict[str, Dict[str, Any]] = {}
        for item in manifest.get("files") or []:
            p = item.get("path") if isinstance(item, dict) else ""
            if not p:
                errors.append("manifest.files 中存在缺少 path 的条目")
                continue
            listed[p] = item
        if not listed:
            errors.append("manifest.files 为空")
        for p, meta in listed.items():
            if p not in seen:
                errors.append(f"manifest 列出的文件在 ZIP 中缺失：{p}")
                continue
            data = read_rel(p)
            if len(data) != meta.get("size"):
                errors.append(f"文件大小不符：{p}（manifest {meta.get('size')}，实际 {len(data)}）")
            actual_hash = _sha256_bytes(data)
            if actual_hash != meta.get("sha256"):
                errors.append(f"文件 SHA256 不符：{p}")
            result["checkedFiles"] += 1
        extra = seen - set(listed) - {manifest_rel, sums_rel}
        if extra:
            errors.append("ZIP 中存在 manifest 未列出的多余文件：" + "、".join(sorted(extra)))

        # SHA256SUMS 必须覆盖 manifest + 所有 payload 文件
        try:
            sums_text = read_rel(sums_rel).decode("utf-8")
        except Exception as exc:
            errors.append(f"SHA256SUMS.txt 读取失败：{exc}")
            sums_text = ""
        sums: Dict[str, str] = {}
        for line in sums_text.splitlines():
            if not line.strip():
                continue
            parts = line.split("  ", 1)
            if len(parts) != 2:
                errors.append(f"SHA256SUMS.txt 行格式非法：{line}")
                continue
            digest, rel = parts[0].strip().lower(), parts[1].strip()
            if rel in sums:
                errors.append(f"SHA256SUMS.txt 重复条目：{rel}")
            sums[rel] = digest
        expected_sum_names = set(listed) | {manifest_rel}
        missing_sums = expected_sum_names - set(sums)
        if missing_sums:
            errors.append("SHA256SUMS.txt 缺少条目：" + "、".join(sorted(missing_sums)))
        for rel, digest in sums.items():
            if rel not in seen:
                errors.append(f"SHA256SUMS.txt 指向 ZIP 中不存在的文件：{rel}")
                continue
            actual = _sha256_bytes(read_rel(rel))
            if actual != digest:
                errors.append(f"SHA256SUMS.txt 校验不符：{rel}")

        # 必需核心文件（按布局版本）
        is_new_layout = schema >= "1.1" or "04_审计报告/综合审计报告.pdf" in seen or bool(prefix)
        if is_new_layout:
            required_files = (
                "00_交付说明/README.html",
                "00_交付说明/检查状态.json",
                "00_交付说明/未完成检查清单.csv",
                "01_BOM/BOM_原始.csv",
                "01_BOM/BOM_修订.csv",
                "01_BOM/DNP及选装清单.csv",
                "02_贴片装配/贴片一致性报告.html",
                "02_贴片装配/装配差异.csv",
                "03_采购/采购清单.csv",
                "03_采购/供应链风险.csv",
                "03_采购/参数核对结果.csv",
                "04_审计报告/BOM审计报告.html",
                "04_审计报告/参数核对报告.html",
                "04_审计报告/多源一致性报告.html",
                "04_审计报告/综合审计报告.pdf",
                "05_工程变更/修复记录.json",
                "05_工程变更/变更摘要.csv",
                "05_工程变更/版本对比报告.html",
                "06_证据/evidence.json",
                "06_证据/verification.json",
                MANIFEST_NAME,
                SUMS_NAME,
            )
        else:
            required_files = (
                "00_交付说明/README.html",
                "00_交付说明/检查状态.json",
                "00_交付说明/未完成检查清单.csv",
                "01_BOM/BOM_原始.csv",
                "05_报告/综合审计报告.html",
                MANIFEST_NAME,
                SUMS_NAME,
            )
        for required in required_files:
            if required not in seen:
                errors.append(f"缺少必需交付文件：{required}")
        if not any(n.startswith("01_BOM/BOM_") and n.endswith(".csv") for n in seen):
            errors.append("01_BOM 下缺少 BOM 文件")
        if "04_审计报告/综合审计报告.pdf" in seen:
            pdf_head = read_rel("04_审计报告/综合审计报告.pdf")[:5]
            if pdf_head != b"%PDF-":
                errors.append("04_审计报告/综合审计报告.pdf 不是有效的 PDF 文件头")
            pdf_size = len(read_rel("04_审计报告/综合审计报告.pdf"))
            if pdf_size < 1000:
                errors.append("04_审计报告/综合审计报告.pdf 内容过小，可能未正确生成")

        # 交付包若包含 CPL，必须能从文件本身确认坐标单位；不能只信 manifest 里的 ok 布尔值。
        # 任务 02：同时逐行重新解析包内 CPL，核对每条实际进入生产的记录 X/Y 是否完整合法。
        # 明确列入 01_BOM/DNP及选装清单.csv 的位号属于不贴装器件，不因缺坐标误报。
        excluded_refs: set = set()
        if "01_BOM/DNP及选装清单.csv" in seen:
            try:
                dnp_text = read_rel("01_BOM/DNP及选装清单.csv").decode("utf-8-sig", "ignore")
                for row in csv.DictReader(io.StringIO(dnp_text)):
                    raw_refs = _clean(row.get("位号") or row.get("designators") or "")
                    for part in re.split(r"[\s,，、;；]+", raw_refs):
                        if part.strip():
                            excluded_refs.add(part.strip().upper())
            except Exception:
                pass
        cpl_rel = next((n for n in sorted(seen) if n.endswith("02_贴片装配/CPL.csv")), "")
        parsed_pkg_cpl = None
        actual_cpl_sha256 = ""
        if cpl_rel:
            try:
                actual_cpl_sha256 = _sha256_bytes(read_rel(cpl_rel))
                parsed_pkg_cpl = parse_cpl_bytes(read_rel(cpl_rel), Path(cpl_rel).name)
                if not _normalize_unit(parsed_pkg_cpl.x_unit) or not _normalize_unit(parsed_pkg_cpl.y_unit):
                    errors.append(
                        f"交付包 CPL 坐标单位未确认：{cpl_rel} 表头与单元格均未保留 mm/mil/in 单位"
                    )
                # 任务 E：两轴单位不一致的坐标文件不能作为生产 CPL（不静默换算）
                elif getattr(parsed_pkg_cpl, "axis_unit_conflict", False):
                    errors.append(
                        f"交付包 CPL 两轴单位不一致：{cpl_rel} -> "
                        + (getattr(parsed_pkg_cpl, "unit_message", "") or "X/Y 单位不同")
                    )
                # 任务 02：X/Y 必须同时存在且为有限合法数值；0/负数/小数合法，空值不能当 0
                for row in parsed_pkg_cpl.rows:
                    ref = _clean(getattr(row, "designator", ""))
                    if ref.upper() in excluded_refs:
                        continue
                    axis_missing = []
                    if row.x is None:
                        axis_missing.append("X")
                    if row.y is None:
                        axis_missing.append("Y")
                    coord_error = _clean(getattr(row, "coord_error", ""))
                    if coord_error or axis_missing:
                        detail = coord_error or (
                            "X 和 Y 都为空" if len(axis_missing) == 2 else f"{axis_missing[0]} 轴为空"
                        )
                        errors.append(
                            f"交付包 CPL 第 {row.source_row} 行 {ref} 坐标不完整或非法：{detail}"
                            "（生产 CPL 要求 X、Y 同时存在且为有限合法数值，空值不能当 0）"
                        )
            except Exception as exc:
                errors.append(f"交付包 CPL 解析失败：{cpl_rel} -> {exc}")

        # P1-03：包内 manifest / evidence / preflight 的快照↔CPL 坐标结果必须互相对应且自洽。
        production_blockers: List[str] = result["productionBlockers"]
        snap_val = manifest.get("cplSnapshotValidation")
        snap_status = ""
        if isinstance(snap_val, dict):
            snap_status = str(snap_val.get("status") or "").upper()
            result["cplSnapshotValidation"] = {
                "status": snap_status,
                "checked": bool(snap_val.get("checked")),
                "compared": snap_val.get("compared"),
                "matched": snap_val.get("matched"),
                "mismatched": snap_val.get("mismatched"),
                "unverifiedCount": snap_val.get("unverifiedCount"),
                "reason": snap_val.get("reason") or "",
            }
        else:
            production_blockers.append("manifest 缺少 cplSnapshotValidation 坐标校验结果")

        # 读取包内 actual evidence / preflight，核对它们与 manifest 声明一致（防止改 manifest 或残留旧证据）
        pkg_evidence: Dict[str, Any] = {}
        pkg_preflight: Dict[str, Any] = {}
        pkg_verification: Dict[str, Any] = {}
        for rel_name, target in (("06_证据/evidence.json", "evidence"),
                                 ("00_交付说明/检查状态.json", "preflight"),
                                 ("06_证据/verification.json", "verification")):
            if rel_name not in seen:
                continue
            try:
                loaded = json.loads(read_rel(rel_name).decode("utf-8"))
            except Exception as exc:
                production_blockers.append(f"{rel_name} 解析失败，无法核对证据一致性：{exc}")
                continue
            if target == "evidence":
                pkg_evidence = loaded if isinstance(loaded, dict) else {}
            elif target == "preflight":
                pkg_preflight = loaded if isinstance(loaded, dict) else {}
            else:
                pkg_verification = loaded if isinstance(loaded, dict) else {}
        if pkg_evidence:
            if _clean(pkg_evidence.get("packageMode")) != _clean(mode):
                production_blockers.append("evidence.json 的 packageMode 与 manifest 不一致")
            if _clean(pkg_evidence.get("status")) != _clean(manifest.get("status")):
                production_blockers.append("evidence.json 的 status 与 manifest 不一致")
            ev_sv = pkg_evidence.get("cplSnapshotValidation") if isinstance(pkg_evidence.get("cplSnapshotValidation"), dict) else {}
            if _clean(ev_sv.get("status")).upper() != snap_status:
                production_blockers.append("evidence.json 的 cplSnapshotValidation 状态与 manifest 不一致")
            ev_ver = pkg_evidence.get("verification") if isinstance(pkg_evidence.get("verification"), dict) else {}
            ver_id_ev = _clean(ev_ver.get("verificationId"))
        else:
            ev_ver = {}
            ver_id_ev = ""
        if pkg_preflight:
            if _clean(pkg_preflight.get("status")) != _clean(manifest.get("status")):
                production_blockers.append("00_交付说明/检查状态.json 的 status 与 manifest 不一致")
            pf_sv = pkg_preflight.get("cplSnapshotValidation") if isinstance(pkg_preflight.get("cplSnapshotValidation"), dict) else {}
            if _clean(pf_sv.get("status")).upper() != snap_status:
                production_blockers.append("00_交付说明/检查状态.json 的 cplSnapshotValidation 状态与 manifest 不一致")
            pf_proc = pkg_preflight.get("procurement") if isinstance(pkg_preflight.get("procurement"), dict) else {}
            ver_id_pf = _clean(pf_proc.get("verificationId"))
        else:
            ver_id_pf = ""
        ver_id_pkg = _clean(pkg_verification.get("verificationId")) if pkg_verification.get("available") else ""
        ver_ids = {x for x in (ver_id_ev, ver_id_pf, ver_id_pkg) if x}
        if len(ver_ids) > 1:
            production_blockers.append("证据文件中的参数核对 verificationId 不一致：" + "、".join(sorted(ver_ids)))

        # 实际 CPL 行数与校验摘要核对：PASSED 不能 compared=0，也不能在无合法排除时少比位号
        actual_cpl_refs = []
        if parsed_pkg_cpl is not None:
            ignored = {_clean(x).upper() for x in (snap_val or {}).get("ignoredDesignators") or [] if _clean(x)}
            excluded_all = set(excluded_refs) | ignored
            for row in parsed_pkg_cpl.rows:
                ref = _clean(getattr(row, "designator", "")).upper()
                if ref and ref not in excluded_all:
                    actual_cpl_refs.append(ref)
            actual_unique_refs = sorted(set(actual_cpl_refs))
        else:
            actual_unique_refs = []

        if mode == "production":
            manifest_status = _clean(manifest.get("status")).upper()
            if manifest_status == "BLOCKED":
                production_blockers.append("正式生产包 status=BLOCKED，不得作为生产资料交付")
            elif manifest_status not in {"PASS", "REVIEW"}:
                production_blockers.append(f"正式生产包 status 非法或缺失：{manifest_status or '（空）'}")
            if manifest.get("productionEligible") is not True:
                production_blockers.append("manifest.productionEligible 未明确为 true")
            elif not isinstance(manifest.get("productionEligibility"), dict):
                production_blockers.append("manifest 缺少 productionEligibility 资格详情")
            task = _clean(manifest.get("deliveryTask"))
            requires_coord = bool(manifest.get("requiresCoordinateValidation")) or task == "smt_assembly"
            if not task:
                production_blockers.append("manifest 缺少 deliveryTask，无法确认交付任务类型")
            if requires_coord and parsed_pkg_cpl is None:
                production_blockers.append("SMT 贴片生产包缺少 02_贴片装配/CPL.csv，不能把必需坐标校验降级为不适用")
            if cpl_rel or requires_coord:
                if not isinstance(snap_val, dict):
                    production_blockers.append("缺少 cplSnapshotValidation，无法确认坐标已验证")
                elif snap_status == "FAILED":
                    production_blockers.append(
                        "CPL 与工程快照坐标一致性校验未通过（cplSnapshotValidation=FAILED）："
                        + snapshot_validation_brief(snap_val)
                    )
                elif snap_status == "UNVERIFIED":
                    production_blockers.append("正式生产包坐标校验为 UNVERIFIED（未完成验证），不得放行")
                elif snap_status != "PASSED":
                    production_blockers.append(f"正式生产包缺少 PASSED 坐标校验结果（当前 {snap_status or 'MISSING'}）")
                else:
                    if snap_val.get("checked") is not True:
                        production_blockers.append("cplSnapshotValidation 声称 PASSED 但 checked 不为 true")
                    try:
                        compared = int(snap_val.get("compared") or 0)
                        matched = int(snap_val.get("matched") or 0)
                        mismatched = int(snap_val.get("mismatched") or 0)
                        unverified = int(snap_val.get("unverifiedCount") or 0)
                    except (TypeError, ValueError):
                        compared = matched = mismatched = unverified = 0
                    if compared <= 0:
                        production_blockers.append("cplSnapshotValidation 声称 PASSED 但 compared=0（未实际比较任何位号）")
                    if matched <= 0:
                        production_blockers.append("cplSnapshotValidation 声称 PASSED 但 matched=0")
                    if mismatched != 0 or unverified != 0:
                        production_blockers.append(
                            f"cplSnapshotValidation 声称 PASSED 但 mismatched={mismatched}/unverified={unverified}"
                        )
                    if matched + mismatched + unverified != compared:
                        production_blockers.append(
                            f"cplSnapshotValidation 计数不自洽：matched({matched})+mismatched({mismatched})+unverified({unverified}) != compared({compared})"
                        )
                    if parsed_pkg_cpl is not None and compared != len(actual_unique_refs):
                        production_blockers.append(
                            f"CPL 实际应比对 {len(actual_unique_refs)} 个贴装位号，但校验只比较了 {compared} 个（无合法排除时不得少比）"
                        )
            if cpl_rel:
                declared_cpl_sha = _clean(manifest.get("cplSha256"))
                if not declared_cpl_sha:
                    production_blockers.append("manifest 缺少 cplSha256，无法确认包内 CPL 就是已验证的文件")
                elif actual_cpl_sha256 and actual_cpl_sha256 != declared_cpl_sha:
                    production_blockers.append(
                        "包内 CPL 实际文件与验证记录不一致（cplSha256 不匹配），不能作为正式生产资料"
                    )
                if pkg_evidence:
                    ev_cpl_sha = _clean(pkg_evidence.get("cplSha256"))
                    if ev_cpl_sha != declared_cpl_sha:
                        production_blockers.append("evidence.json 的 cplSha256 与 manifest 不一致")
            if parsed_pkg_cpl is not None and isinstance(manifest.get("cplValidation"), dict):
                if manifest["cplValidation"].get("ok") is not True:
                    production_blockers.append("正式生产包 cplValidation.ok 不为 true")
        else:
            # 内部审计包：不要求可生产，但如实标记 productionEligible=false
            if manifest.get("productionEligible") is True:
                production_blockers.append("内部审计包不得声明 productionEligible=true")

        # 对外生产交付包脱敏校验：既看文件名，也看实际 JSON/CSV 内容
        if mode == "production":
            for n in sorted(seen):
                for marker in RESTRICTED_PRODUCTION_MARKERS:
                    if marker in n:
                        errors.append(f"对外生产交付包包含受限内部文件：{n}")
                        break
            if not manifest.get("excludedForProduction"):
                warnings.append("manifest 未声明对外生产包排除项")
            cpl_val = manifest.get("cplValidation")
            if isinstance(cpl_val, dict) and cpl_val.get("ok") is False:
                errors.append("CPL 导出回读校验未通过：" + "；".join(cpl_val.get("errors") or []))
            # v0.6.7 复核修复：对外生产包校验必须覆盖所有 JSON 与 CSV 文件，
            # 不能只扫描 00/05/06 固定文件或 01_BOM，否则其他目录夹带成本列会漏检。
            for rel in sorted(n for n in seen if n.endswith(".json")):
                try:
                    obj = json.loads(read_rel(rel).decode("utf-8"))
                except Exception:
                    continue
                hits = _find_sensitive_json_paths(obj)
                if hits:
                    errors.append(f"对外生产交付包内容包含受限成本字段：{rel} -> {', '.join(hits[:8])}")
            for rel in sorted(n for n in seen if n.endswith(".csv")):
                hits = _csv_header_sensitive_hits(read_rel(rel))
                if hits:
                    errors.append(f"对外生产交付包 CSV 含受限成本列：{rel} -> {', '.join(hits)}")
            # v0.6.7 二次复核修复：除表头/JSON 字段名外，再扫全部文本类文件的正文，
            # 防止备注/消息等自由文本夹带“采购价 0.03”等价格或采购历史信息。
            for rel in sorted(seen):
                if rel in {manifest_rel, sums_rel}:
                    continue
                if not rel.lower().endswith((".json", ".csv", ".html", ".txt", ".md", ".xml")):
                    continue
                try:
                    text = read_rel(rel).decode("utf-8-sig")
                except Exception:
                    text = read_rel(rel).decode("utf-8", "ignore")
                hits = _sensitive_text_hits(text)
                if hits:
                    errors.append(
                        f"对外生产交付包文本包含疑似价格/采购信息：{rel} -> {', '.join(hits[:5])}"
                    )
        result["integrityOk"] = not errors
        result["productionBlockers"] = list(production_blockers)
        if production_blockers:
            # 生产资格问题也并入 errors，保持 ok=False 的兼容语义；integrityOk 单独反映结构/哈希完整性
            errors.extend(production_blockers)
        result["productionEligible"] = bool(
            mode == "production" and manifest.get("productionEligible") is True
            and result["integrityOk"] and not production_blockers
        )
        result["ok"] = not errors
        return result


def build_package_from_files(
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
    previous_bom_path: Optional[str] = None,
    profile: str = "personal",
    variant: str = "",
    revision: str = "",
    boards: int = 1,
    mode: str = "production",
    rule_pack: str = "",
) -> Tuple[bytes, Dict[str, Any]]:
    """从文件读取数据，运行打样前检查并生成交付 ZIP 字节。"""
    from .io import load_bom
    from .verify import ParameterCatalog, verify_bom_file

    bom_file = Path(bom_path)
    items = load_bom(bom_file)
    bom_text = ""
    try:
        raw = bom_file.read_bytes()
        for enc in ("utf-8-sig", "utf-8", "utf-16", "gbk"):
            try:
                bom_text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    except Exception:
        bom_text = ""
    snapshot = json.loads(Path(snapshot_path).read_text(encoding="utf-8-sig")) if snapshot_path else None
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
    previous_items = None
    previous_bom_name = ""
    if previous_bom_path:
        prev_file = Path(previous_bom_path)
        previous_items = load_bom(prev_file)
        previous_bom_name = prev_file.name
    preflight = preflight_bom(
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
    return build_delivery_zip(
        preflight,
        items,
        bom_text=bom_text,
        bom_name=bom_file.name,
        snapshot=snapshot,
        cpl=cpl,
        verify_result=verify_result,
        supply=supply,
        pcb_export=pcb_export,
        source_meta=source_meta,
        mode=mode,
        boards=boards,
        rule_pack=rule_pack,
        fix_record=change_record if isinstance(change_record, dict) else None,
        previous_items=previous_items,
        previous_bom_name=previous_bom_name,
    )


def write_delivery_package(data: bytes, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target
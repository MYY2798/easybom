"""v0.6.3 多源工程一致性检查：原理图、PCB、BOM、CPL、采购目录联合核对。

定位：
- 复用 v0.6.2 的统一器件实例模型（``instances.build_instance_index``）与 v0.5 的
  BOM↔CPL 检查（``cpl.check_bom_cpl``），把原理图、PCB、BOM、CPL、采购核对结果
  汇总到一张“位号 × 数据源”一致性矩阵，并输出联合核对报告与规则证据；
- 15 条跨源规则覆盖器件缺漏、封装/参数/层别冲突、PCB↔CPL 坐标偏差、装配变体、生产版本、
  来源过期与实例歧义；已有 CPL 规则直接复用，不把同一个缺陷重复报告；
- 数据源缺失时不会当成通过：对应规则记入“跳过原因”，结论状态变为 INCOMPLETE，
  避免用户误以为工程已经完整检查。

边界：
- 只做跨文件/快照的一致性核对，不修改任何工程文件；
- 不判断 PCB 可制造性、热设计、电气正确性等需要专业工具验证的内容。
"""
from __future__ import annotations

import csv
import html as _html
import json
import math
import re
import tempfile
from collections import Counter, OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .cpl import (
    COORDINATE_MISMATCH_SUGGESTION,
    CplParseResult,
    CplRow,
    _header_unit,
    _normalize_unit,
    _packages_compatible,
    _read_cpl_rows,
    check_bom_cpl,
    classify_bom_item,
    compare_cpl_to_pcb,
    coordinate_mismatch_message,
    map_cpl_headers,
    parse_cpl,
    snapshot_validation_summary,
)
from .instances import (
    ASSEMBLY_DNP,
    ASSEMBLY_OPTIONAL,
    ASSEMBLY_SMT,
    ASSEMBLY_THT,
    ROLE_DOCUMENT,
    ROLE_ELECTRICAL,
    ROLE_FIDUCIAL,
    ROLE_MECHANICAL,
    ROLE_MOUNTING,
    ROLE_TESTPOINT,
    ROLE_UNKNOWN,
    build_instance_index,
    finding_id_for,
    infer_assembly,
    infer_role,
    norm_designator,
    normalize_snapshot,
)
from .model import BomItem, _clean_text, split_designators
from .parameters import (
    parse_capacitance,
    parse_current,
    parse_inductance,
    parse_power,
    parse_resistance,
    parse_tolerance,
    parse_voltage,
)

CONSISTENCY_VERSION = "1.0"

# 15 条跨源一致性规则：顺序固定，供矩阵、报告与测试稳定引用。
CONSISTENCY_RULES: "OrderedDict[str, Dict[str, str]]" = OrderedDict([
    ("schematic_missing_in_bom", {
        "title": "原理图器件未进入 BOM", "level": "Error", "column": "bom",
        "description": "原理图中应采购器件未出现在 BOM，可能漏采购或未加入 BOM。",
    }),
    ("bom_missing_in_schematic", {
        "title": "BOM 位号无法关联原理图", "level": "Warning", "column": "schematic",
        "description": "BOM 包含无法在原理图中找到对应器件的位号，需要确认版本是否一致。",
    }),
    ("schematic_missing_in_pcb", {
        "title": "原理图器件未同步到 PCB", "level": "Error", "column": "pcb",
        "description": "原理图中应布局器件未出现在 PCB 元件清单。",
    }),
    ("pcb_missing_in_schematic", {
        "title": "PCB 存在孤立电气元件", "level": "Warning", "column": "schematic",
        "description": "PCB 存在无法关联到原理图的电气元件，需要确认是否人为添加或版本不一致。",
    }),
    ("schematic_pcb_package_mismatch", {
        "title": "原理图与 PCB 封装不一致", "level": "Error", "column": "pcb",
        "description": "同一器件在原理图与 PCB 的封装名称明显不兼容。",
    }),
    ("schematic_bom_value_mismatch", {
        "title": "原理图与 BOM 参数冲突", "level": "Error", "column": "bom",
        "description": "同一器件在原理图与 BOM 中的值不一致（支持 4K7/4700Ω 等写法归一）。",
    }),
    ("pcb_bom_package_mismatch", {
        "title": "PCB 与 BOM 封装冲突", "level": "Error", "column": "bom",
        "description": "同一器件在 PCB 与 BOM 中的封装明显不兼容。",
    }),
    ("pcb_missing_in_cpl", {
        "title": "应贴装 PCB 元件缺少坐标", "level": "Error", "column": "cpl",
        "description": "PCB 中应 SMT 贴装的元件没有出现在坐标文件（CPL）。",
    }),
    ("cpl_missing_in_pcb", {
        "title": "坐标文件包含 PCB 未知元件", "level": "Error", "column": "pcb",
        "description": "坐标文件里的位号在 PCB 元件清单中找不到。",
    }),
    ("pcb_cpl_side_mismatch", {
        "title": "PCB 与坐标文件装配面冲突", "level": "Error", "column": "cpl",
        "description": "同一器件在 PCB 与坐标文件中的贴装面（Top/Bottom）不一致。",
    }),
    ("pcb_cpl_coordinate_mismatch", {
        "title": "PCB 与坐标文件坐标不一致", "level": "Error", "column": "cpl",
        "description": "同一器件在工程快照 PCB 坐标与坐标文件（CPL）坐标换算到毫米后偏差超过容差（默认 0.05 mm），"
                       "通常表示工程里移动了器件但 CPL 还是旧版本。",
    }),
    ("assembly_variant_mismatch", {
        "title": "装配版本不一致", "level": "Error", "column": "",
        "description": "工程快照与各来源文件声明的装配变体不一致。",
    }),
    ("manufacturing_revision_mismatch", {
        "title": "生产文件版本与工程不一致", "level": "Error", "column": "",
        "description": "工程快照与来源文件声明的修订/生产版本不一致。",
    }),
    ("source_document_stale", {
        "title": "来源文件可能来自旧工程快照", "level": "Warning", "column": "",
        "description": "来源文件被标记过期、摘要不同或生成时间早于当前工程快照。",
    }),
    ("component_identity_ambiguous", {
        "title": "元件实例关联存在歧义", "level": "Warning", "column": "",
        "description": "多板同位号或同板多候选导致无法唯一确认器件实例。",
    }),
])

CPL_RULE_TITLES: Dict[str, str] = {
    "duplicate_cpl_ref": "坐标文件位号重复",
    "bom_missing_in_cpl": "BOM 应贴位号缺少坐标",
    "cpl_missing_in_bom": "坐标文件位号不在 BOM",
    "dnp_in_cpl": "DNP/不贴器件出现在坐标文件",
    "variant_mismatch": "选装器件与坐标文件不一致",
    "through_hole_in_cpl": "插件/手焊器件出现在坐标文件",
    "mechanical_in_cpl": "测试点/结构件出现在坐标文件",
    "invalid_coordinate": "坐标缺失或无法解析",
    "invalid_rotation": "旋转角度无法解析",
    "invalid_layer": "层别无法解析",
    "cpl_package_mismatch": "BOM 与 CPL 封装不一致",
    "assembly_qty_mismatch": "应贴数量与 CPL 位号数量不一致",
}

# v0.6.3 分级检查模板：template 决定“必需数据源”和参与检查范围。
CONSISTENCY_PROFILES: Dict[str, Dict[str, Any]] = {
    "personal": {
        "label": "个人打样",
        "requiredSources": ["bom"],
        "enabledRules": list(CONSISTENCY_RULES.keys()),
        "description": "以 BOM 为基础；提供工程快照/CPL/目录后自动追加相应检查，不把缺少数据当作通过。",
    },
    "strict": {
        "label": "工程严格",
        "requiredSources": ["bom", "schematic", "pcb", "cpl"],
        "enabledRules": list(CONSISTENCY_RULES.keys()),
        "description": "要求 BOM、原理图、PCB、CPL 全部提供后，才认为工程同步与装配一致性检查完成。",
    },
    "smt": {
        "label": "SMT 批量",
        "requiredSources": ["bom", "cpl"],
        "enabledRules": list(CONSISTENCY_RULES.keys()),
        "description": "重点关注贴装文件一致性、DNP/选装与封装/层别。",
    },
    "production": {
        "label": "完整生产",
        "requiredSources": ["bom", "schematic", "pcb", "cpl", "catalog"],
        "enabledRules": list(CONSISTENCY_RULES.keys()),
        "description": "要求工程、装配文件与采购参数目录全部提供，用于完整生产前联合检查。",
    },
}

_SOURCE_LABELS = {
    "bom": "BOM",
    "schematic": "原理图",
    "pcb": "PCB",
    "cpl": "CPL 坐标",
    "catalog": "采购参数目录",
}

_STANDARD_VARIANTS = {"", "STANDARD", "DEFAULT", "默认", "标准", "标准版"}

_DISCLAIMER = (
    "EasyBOM 可以确认当前配置范围内的 BOM、装配文件和采购核对结果；"
    "电气正确性、PCB 可制造性、热设计等仍需相应的专业验证。"
)

_PCB_HEADER_EXTRA = {
    "value": ["value", "comment", "值", "参数", "标称值", "器件值", "comment/value"],
    "componentid": ["componentid", "component_id", "primitiveid", "primitive_id", "器件id", "器件编号"],
    "mpn": ["mpn", "manufacturer part", "manufacturer part number", "制造商料号", "型号"],
    "supplier_pn": ["supplier_pn", "supplier part", "supplier id", "供应商料号", "采购料号", "立创编号"],
}

RULE_SHORT_LABELS = {
    "schematic_missing_in_bom": "未进入 BOM",
    "bom_missing_in_schematic": "BOM 无法关联原理图",
    "schematic_missing_in_pcb": "PCB 未同步",
    "pcb_missing_in_schematic": "PCB 孤立器件",
    "schematic_pcb_package_mismatch": "原理图/PCB 封装不符",
    "schematic_bom_value_mismatch": "参数冲突",
    "pcb_bom_package_mismatch": "PCB/BOM 封装不符",
    "pcb_missing_in_cpl": "缺少坐标",
    "cpl_missing_in_pcb": "CPL 未知器件",
    "pcb_cpl_side_mismatch": "贴片面冲突",
    "pcb_cpl_coordinate_mismatch": "坐标不一致",
    "bom_missing_in_cpl": "缺少坐标",
    "cpl_missing_in_bom": "CPL 多余位号",
    "duplicate_cpl_ref": "坐标重复",
    "dnp_in_cpl": "DNP 出现在 CPL",
    "variant_mismatch": "选装/变体不一致",
    "through_hole_in_cpl": "插件出现在 CPL",
    "mechanical_in_cpl": "测试点/结构件出现在 CPL",
    "invalid_coordinate": "坐标无法解析",
    "invalid_rotation": "角度无法解析",
    "invalid_layer": "层别无法解析",
    "cpl_package_mismatch": "CPL 封装不符",
    "assembly_qty_mismatch": "贴装数量不一致",
    "component_identity_ambiguous": "身份歧义",
    "resistance_mismatch": "阻值冲突",
    "capacitance_mismatch": "容值冲突",
    "inductance_mismatch": "感值冲突",
    "package_dimension_mismatch": "封装不符",
    "supplier_mpn_mismatch": "料号不符",
    "supplier_manufacturer_mismatch": "厂商不符",
    "supplier_category_mismatch": "类别不符",
}


# ---------------------------------------------------------------------------
# 基础归一与解析辅助
# ---------------------------------------------------------------------------

def _clean(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _norm_variant(value: Any) -> str:
    text = _clean(value).upper()
    return "STANDARD" if text in _STANDARD_VARIANTS else text


def _norm_side(value: Any) -> str:
    text = _clean(value).lower()
    if text in {"top", "t", "front", "顶层", "顶面", "正面", "top layer", "1"}:
        return "Top"
    if text in {"bottom", "b", "back", "底层", "底面", "背面", "bottom layer", "2"}:
        return "Bottom"
    return ""


def _parse_ts(value: Any) -> Optional[datetime]:
    text = _clean(value)
    if not text:
        return None
    cleaned = text.replace("T", " ").replace("Z", "")
    cleaned = re.sub(r"[+-]\d{2}:?\d{2}$", "", cleaned).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(cleaned[:len(fmt) + 2].strip(), fmt)
        except ValueError:
            continue
    return None


_EQUIV_PARSERS = {
    "resistance": parse_resistance,
    "capacitance": parse_capacitance,
    "inductance": parse_inductance,
    "voltage": parse_voltage,
    "current": parse_current,
    "tolerance": parse_tolerance,
    "power": parse_power,
}


def _detect_quantity(text: str) -> Optional[str]:
    """从显式单位或常见紧凑写法推断物理量；无上下文纯三位数字不猜。"""
    raw = _clean(text)
    if not raw:
        return None
    if "精度" in raw or "tolerance" in raw.lower():
        return "tolerance"
    # 先剥离值尾部的 "±1%" / "1% (F)" 容差标记，避免把带公差的阻容值误判成精度
    value_part = re.sub(
        r"\s*[±]?\s*\d+(?:\.\d+)?\s*%(?:\s*\([^)]*\))?\s*$", "", raw
    ).strip()
    if not value_part:
        return "tolerance" if ("%" in raw or "±" in raw) else None
    s = value_part
    if "%" in s and re.fullmatch(r"[±]?\s*\d+(?:\.\d+)?\s*%", s):
        return "tolerance"
    if re.search(r"(?i)(?:Ω|ω|ohm|欧姆|欧)", s):
        return "resistance"
    if re.search(r"\d\s*(?:p|n|u|µ|μ|m)?f\b", s, re.IGNORECASE) or re.search(
        r"\d\s*(?:p|n|u|µ|μ)?F\s*$", s, re.IGNORECASE
    ):
        return "capacitance"
    if re.search(r"\d\s*(?:p|n|u|µ|μ|m)?h\b", s, re.IGNORECASE) or re.search(
        r"\d\s*H\s*$", s, re.IGNORECASE
    ):
        return "inductance"
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?\s*(?:mv|kv|v)\s*(?:dc|ac)?", s, re.IGNORECASE):
        return "voltage"
    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?\s*(?:ua|ma|a)", s, re.IGNORECASE):
        return "current"
    if re.fullmatch(r"\d+(?:\.\d+)?\s*/\s*\d+(?:\.\d+)?\s*w", s, re.IGNORECASE) or re.fullmatch(
        r"\d+(?:\.\d+)?\s*(?:mw|w)", s, re.IGNORECASE
    ):
        return "power"
    # 无显式 F 的紧凑电容写法：4u7 / 4n7 / 4p7（v0.6.7 复核修复）
    if re.fullmatch(r"\d+(?:\.\d+)?[pnuµμ]\d+(?:[fF])?", s):
        return "capacitance"
    # 无显式 Ω 的紧凑电阻写法：4K7 / 4R7 / R47 / 10k / 4.7k / 10M / 4m7
    if re.fullmatch(r"(?:[rR]\d+(?:\.\d+)?|\d+(?:\.\d+)?[rRkKmM]\d+|\d+(?:\.\d+)?[rRkKmM])", s):
        return "resistance"
    return None


def _category_quantity(category: str = "", designator: str = "") -> Optional[str]:
    cat = _clean(category)
    if not cat and designator:
        try:
            from .model import infer_category
            cat = _clean(infer_category([designator], "", "", ""))
        except Exception:
            cat = ""
    low = cat.lower()
    if "电阻" in cat or "resistor" in low:
        return "resistance"
    if "电容" in cat or "capacitor" in low:
        return "capacitance"
    if "电感" in cat or "inductor" in low:
        return "inductance"
    return None


def _parse_equal(quantity: str, a: str, b: str) -> bool:
    parser = _EQUIV_PARSERS.get(quantity)
    if parser is None:
        return False
    try:
        va, vb = parser(a), parser(b)
    except Exception:
        return False
    if va is None or vb is None:
        return False
    # 相对误差判定，避免小量级下绝对容差把 100pF 与 101pF 误判为相等
    return math.isclose(float(va), float(vb), rel_tol=1e-6, abs_tol=0.0)


def _is_compact_value_token(text: str) -> bool:
    """判断是否为 4u7 / 4n7 这类带 SI 前缀但未写单位的紧凑数值写法。

    这类写法本身可能对应电容或电感（取决于类别上下文）；仅当另一端已经给出
    明确量纲时，才借用那个量纲的解析器核对，避免无上下文时乱猜。
    """
    s = _clean(text)
    return bool(re.fullmatch(r"\d+(?:\.\d+)?[pnuµμmMkKrR]\d+(?:[fFhH]|Ω|ohm)?", s))


def values_equivalent(a: Any, b: Any, *, category: str = "", designator: str = "") -> bool:
    """比较两个器件值是否等价：先定物理量，再同量纲解析比较。

    返回 True 表示可确认等价；False 表示不同量纲/数值不一致/无法判定。
    无法解析的参数不再默认视为一致，大小写 SI 前缀（M 与 m）保持语义。
    """
    ta, tb = _clean(a), _clean(b)
    if not ta or not tb:
        return False
    # v0.6.7 复核修复：完全相同的文本（如 STM32G431、同一料号）应直接判等价，
    # 不能被“非 R/C/L 数值参数”误报为原理图/BOM 不一致；大小写敏感，不影响 M/m 区分。
    if ta == tb:
        return True
    q_ctx = _category_quantity(category, designator)
    if q_ctx:
        return _parse_equal(q_ctx, ta, tb)
    qa, qb = _detect_quantity(ta), _detect_quantity(tb)
    if qa and qb:
        if qa != qb:
            return False
        return _parse_equal(qa, ta, tb)
    if qa and not qb:
        # 一端有明确量纲、另一端是无单位紧凑写法（如 4u7 对 4700nF）：借用量纲核对
        if _is_compact_value_token(tb):
            return _parse_equal(qa, ta, tb)
        return False
    if qb and not qa:
        if _is_compact_value_token(ta):
            return _parse_equal(qb, ta, tb)
        return False
    if not qa and not qb:
        # v0.6.7 二次复核修复：双方都无法识别为物理量时，按非数值型号/标识文本做大小写不敏感比较
        # （如 STM32G431 与 stm32g431）。该分支不会走到 10MΩ/10mΩ 等已识别量纲，因此不破坏 SI 前缀语义。
        return ta.casefold() == tb.casefold()
    # 无法解析具体物理量或数值时返回 False（无法确认等价，不默认放行）
    return False


def _norm_header(text: Any) -> str:
    s = _clean(text).lower()
    s = re.sub(r"[\(（].*?[\)）]", "", s)
    s = re.sub(r"[\s_\-./]+", "", s)
    return s


# ---------------------------------------------------------------------------
# PCB 元件导出清单（CSV/XLSX）解析，兼容 EDA 导出与手写清单
# ---------------------------------------------------------------------------

def parse_pcb_export(path: Path, source_name: str = "") -> Dict[str, Any]:
    """解析 PCB 元件导出清单 CSV/XLSX，返回可并入快照的 PCB 组件列表。

    至少需要位号列（Designator/位号）；封装、层别、坐标、值等列按别名尽量识别。
    """
    p = Path(path)
    raw_rows, name = _read_cpl_rows(p, source_name)
    header_idx: Optional[int] = None
    mapping: Dict[str, int] = {}
    for idx, row in enumerate(raw_rows[:12]):
        m = map_cpl_headers(row)
        normalized = [_norm_header(h) for h in row]
        extra: Dict[str, int] = {}
        for field_name, aliases in _PCB_HEADER_EXTRA.items():
            alias_keys = {_norm_header(a) for a in aliases}
            for col, key in enumerate(normalized):
                if key and key in alias_keys:
                    extra[field_name] = col
                    break
        if "designator" in m:
            header_idx = idx
            mapping = dict(m)
            mapping.update(extra)
            break
    if header_idx is None:
        raise ValueError("没有识别到 PCB 元件清单表头：至少需要位号（Designator/位号）列。")

    # v0.6.7 补强：若 PCB 导出清单表头明确写了坐标单位（如 Mid X (mm) / Mid Y (mm)），
    # 则把单位随导出结果带给快照，供 CPL 坐标↔快照坐标比对使用；表头未写或两轴不同则留空不猜。
    header_row = raw_rows[header_idx]
    x_col = mapping.get("x")
    y_col = mapping.get("y")
    pcb_x_unit = _header_unit(header_row[x_col]) if x_col is not None and x_col < len(header_row) else ""
    pcb_y_unit = _header_unit(header_row[y_col]) if y_col is not None and y_col < len(header_row) else ""
    pcb_unit = pcb_x_unit if (pcb_x_unit and pcb_x_unit == pcb_y_unit) else ""

    def cell(row: List[Any], field: str) -> Any:
        idx = mapping.get(field)
        return row[idx] if idx is not None and idx < len(row) else ""

    components: List[Dict[str, Any]] = []
    skipped = 0
    for offset, raw_row in enumerate(raw_rows[header_idx + 1:], start=header_idx + 2):
        if not any(_clean_text(v) for v in raw_row):
            continue
        refs = split_designators(cell(raw_row, "designator"))
        if not refs:
            skipped += 1
            continue
        footprint = _clean(cell(raw_row, "package"))
        layer = _clean(cell(raw_row, "layer"))
        x = cell(raw_row, "x")
        y = cell(raw_row, "y")
        rot = cell(raw_row, "rotation")
        value = _clean(cell(raw_row, "value"))
        comp_id = _clean(cell(raw_row, "componentid"))
        for ref in refs:
            comp: Dict[str, Any] = {
                "designator": norm_designator(ref),
                "componentId": comp_id,
                "footprint": footprint,
                "layer": layer,
                "value": value,
                "mpn": _clean(cell(raw_row, "mpn")),
                "supplier_pn": _clean(cell(raw_row, "supplier_pn")),
                "addIntoBom": None,
                "sourceRow": offset,
            }
            for key, raw in (("x", x), ("y", y), ("rotation", rot)):
                matched = re.search(r"[-+]?\d+(?:\.\d+)?", _clean(raw))
                if matched:
                    try:
                        comp[key] = float(matched.group(0))
                    except ValueError:
                        pass
            components.append(comp)
    return {
        "name": source_name or name or p.name,
        "source": "pcb_export",
        "components": components,
        "unit": _normalize_unit(pcb_unit) or pcb_unit,
        "skippedRows": skipped,
        "rowCount": len(components),
    }


def parse_pcb_export_bytes(data: bytes, filename: str = "pcb.csv") -> Dict[str, Any]:
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".xlsx", ".xls"}:
        suffix = ".csv"
    with tempfile.TemporaryDirectory(prefix="easybom-pcb-") as tmp:
        path = Path(tmp) / ("pcb" + suffix)
        path.write_bytes(data)
        return parse_pcb_export(path, source_name=filename)


def _snapshot_pcb_count(snapshot: Optional[Dict[str, Any]]) -> int:
    total = 0
    for board in (snapshot or {}).get("boards") or []:
        total += len((board.get("pcb") or {}).get("components") or [])
    return total


def merge_pcb_export(snapshot: Optional[Dict[str, Any]], pcb_export: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """把 PCB 导出清单并入工程快照；已有快照 PCB 器件时优先保留快照 PCB。"""
    if not pcb_export or not pcb_export.get("components"):
        return snapshot
    if snapshot and _snapshot_pcb_count(snapshot) > 0:
        return snapshot
    base = dict(snapshot or {})
    if not base:
        base = {
            "schemaVersion": "1.0",
            "projectId": "",
            "projectName": pcb_export.get("name") or "PCB 导出",
            "variant": "STANDARD",
            "revision": "",
            "generatedAt": "",
            "source": "pcb_export",
            "boards": [],
        }
    boards = list(base.get("boards") or [])
    boards.append({
        "boardId": "PCB-EXPORT",
        "name": "PCB导出",
        "pages": [],
        "pcb": {
            "docId": "PCB-EXPORT",
            "name": pcb_export.get("name") or "PCB 导出",
            "uuid": "",
            "unit": pcb_export.get("unit") or "",
            "components": list(pcb_export.get("components") or []),
        },
    })
    base["boards"] = boards
    base["source"] = (str(base.get("source") or "") + "+pcb_export").strip("+")
    return base


def parse_cpl_bytes(data: bytes, filename: str = "cpl.csv") -> CplParseResult:
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".xlsx", ".xls"}:
        suffix = ".csv"
    with tempfile.TemporaryDirectory(prefix="easybom-cpl-") as tmp:
        path = Path(tmp) / ("cpl" + suffix)
        path.write_bytes(data)
        return parse_cpl(path, source_name=filename)


# ---------------------------------------------------------------------------
# 来源元数据（变体、修订、快照摘要、生成时间）
# ---------------------------------------------------------------------------

def normalize_source_meta(meta: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(meta, dict):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for source, raw in meta.items():
        key = _clean(source).lower()
        if key not in {"bom", "schematic", "pcb", "cpl", "catalog"}:
            continue
        if isinstance(raw, dict):
            item: Dict[str, Any] = {}
            for field in ("revision", "variant", "generatedAt", "snapshotDigest", "stale", "name", "path"):
                if field in raw and raw.get(field) not in (None, ""):
                    item[field] = raw.get(field)
            out[key] = item
    return out


def _load_sidecar_meta(path: Path) -> Dict[str, Any]:
    sidecar = Path(str(path) + ".meta.json")
    if sidecar.exists():
        try:
            obj = json.loads(sidecar.read_text(encoding="utf-8-sig"))
            return obj if isinstance(obj, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


# ---------------------------------------------------------------------------
# 核心联合检查
# ---------------------------------------------------------------------------

def check_consistency(
    items: Sequence[BomItem],
    snapshot: Optional[Dict[str, Any]] = None,
    cpl: Optional[CplParseResult] = None,
    verify_result: Optional[Dict[str, Any]] = None,
    *,
    source_meta: Optional[Dict[str, Any]] = None,
    profile: str = "strict",
    variant: str = "",
    revision: str = "",
    bom_name: str = "",
    pcb_export: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """执行多源工程一致性联合检查，返回结构化结果。"""
    profile_key = _clean(profile).lower() or "strict"
    if profile_key not in CONSISTENCY_PROFILES:
        raise ValueError(f"未知的检查模板：{profile}（可选：{', '.join(CONSISTENCY_PROFILES)}）")
    profile_cfg = CONSISTENCY_PROFILES[profile_key]
    enabled_rules = set(profile_cfg["enabledRules"])

    # 快照优先级：显式工程快照；若 PCB 只有导出清单则并入快照。
    snap_in = snapshot
    if variant and isinstance(snap_in, dict):
        snap_in = dict(snap_in)
        snap_in["variant"] = variant
    if revision and isinstance(snap_in, dict):
        snap_in = dict(snap_in)
        snap_in["revision"] = revision
    snap_in = merge_pcb_export(snap_in, pcb_export)
    norm_snapshot = normalize_snapshot(snap_in) if snap_in else None
    if norm_snapshot and variant:
        norm_snapshot["variant"] = variant
    if norm_snapshot and revision:
        norm_snapshot["revision"] = revision

    cpl_rows = list(cpl.rows) if cpl is not None else []
    index = build_instance_index(items, norm_snapshot or {}, cpl_rows=cpl_rows)
    instances = list(index.get("instances") or [])
    by_designator: Dict[str, List[Dict[str, Any]]] = {}
    for inst in instances:
        by_designator.setdefault(inst["designator"], []).append(inst)

    sch_refs: Dict[str, List[Dict[str, Any]]] = {}
    pcb_refs: Dict[str, List[Dict[str, Any]]] = {}
    bom_refs: Dict[str, List[Dict[str, Any]]] = {}
    for inst in instances:
        ref = inst["designator"]
        for comp in inst.get("schematicCandidates") or []:
            sch_refs.setdefault(ref, []).append(comp)
        for comp in inst.get("pcbCandidates") or []:
            pcb_refs.setdefault(ref, []).append(comp)
        for row in inst.get("bomCandidates") or []:
            bom_refs.setdefault(ref, []).append(row)

    cpl_refs: Dict[str, List[CplRow]] = {}
    for row in cpl_rows:
        ref = norm_designator(row.designator)
        if ref:
            cpl_refs.setdefault(ref, []).append(row)

    bom_available = bool(items)
    sch_available = bool(sch_refs)
    pcb_available = bool(pcb_refs)
    cpl_available = cpl is not None
    catalog_available = verify_result is not None

    meta = normalize_source_meta(source_meta)
    has_explicit_meta = bool(meta)
    if norm_snapshot:
        for source, field in (("schematic", "variant"), ("pcb", "variant")):
            if norm_snapshot.get("variant") and source not in meta:
                meta.setdefault(source, {})[field] = norm_snapshot.get("variant")
    # 来源文件名称写入来源信息
    if bom_name:
        meta.setdefault("bom", {}).setdefault("name", bom_name)
    if cpl is not None and cpl.source:
        meta.setdefault("cpl", {}).setdefault("name", cpl.source)
    if pcb_export and pcb_export.get("name"):
        meta.setdefault("pcb", {}).setdefault("name", pcb_export["name"])

    sources: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
    source_counts = {
        "bom": len(items),
        "schematic": sum(len(v) for v in sch_refs.values()),
        "pcb": sum(len(v) for v in pcb_refs.values()),
        "cpl": len(cpl_rows),
        "catalog": len((verify_result or {}).get("parameterChecks") or []) if verify_result else 0,
    }
    for key in ("bom", "schematic", "pcb", "cpl", "catalog"):
        available = {
            "bom": bom_available, "schematic": sch_available, "pcb": pcb_available,
            "cpl": cpl_available, "catalog": catalog_available,
        }[key]
        item: Dict[str, Any] = {
            "key": key,
            "label": _SOURCE_LABELS[key],
            "available": available,
            "required": key in profile_cfg["requiredSources"],
            "count": source_counts[key],
            "name": _clean((meta.get(key) or {}).get("name")) or (
                {"bom": bom_name, "cpl": cpl.source if cpl else "", "pcb": (pcb_export or {}).get("name") or ""}.get(key, "")
            ),
        }
        if key == "schematic":
            item["boardCount"] = index.get("summary", {}).get("boardCount", 0)
        if key == "cpl" and cpl is not None:
            item.update({
                "unique": len(cpl_refs), "skippedRows": cpl.skipped_rows,
                "hasLayer": cpl.has_layer, "hasRotation": cpl.has_rotation, "hasPackage": cpl.has_package,
            })
        if key == "catalog" and verify_result is not None:
            item["verificationId"] = verify_result.get("verificationId", "")
            item["findings"] = len(verify_result.get("findings") or [])
        if not available:
            item["reason"] = "未提供数据"
        sources[key] = item

    issues: List[Dict[str, Any]] = []
    evaluated: set = set()
    skipped: Dict[str, str] = {}
    reused_rules: Counter = Counter()
    reported_pairs: set = set()
    bom_value_blank_refs: List[str] = []

    def skip(rule: str, reason: str) -> None:
        if rule not in evaluated and rule in CONSISTENCY_RULES:
            skipped[rule] = reason

    def add_finding(rule: str, level: str, refs: Sequence[str], message: str,
                    suggestion: str = "", *, column: str = "", evidence: Optional[Dict[str, Any]] = None,
                    reused: bool = False, row: int = 0) -> Dict[str, Any]:
        designators = [norm_designator(r) for r in refs if _clean(r)]
        rule_meta = CONSISTENCY_RULES.get(rule) or {}
        finding: Dict[str, Any] = {
            "level": level,
            "rule": rule,
            "ruleTitle": rule_meta.get("title") or CPL_RULE_TITLES.get(rule) or rule,
            "designators": designators,
            "message": message,
            "suggestion": suggestion,
            "row": int(row or 0),
            "column": column or rule_meta.get("column", ""),
            "source": "cpl" if reused else "consistency",
            "reused": bool(reused),
            "evidence": evidence or {},
        }
        finding["findingId"] = finding_id_for(finding)
        issues.append(finding)
        return finding

    def role_of(ref: str) -> str:
        insts = by_designator.get(ref) or []
        if insts:
            return insts[0].get("role") or ROLE_UNKNOWN
        return infer_role(ref)

    def assembly_of(ref: str) -> str:
        insts = by_designator.get(ref) or []
        if insts:
            return insts[0].get("assembly") or ""
        return ""

    # ---- 先复用现有 BOM↔CPL 检查，映射两个与 PCB 重合的规则避免重复 ----
    if cpl is not None:
        cpl_check = check_bom_cpl(list(items), cpl)
        for issue in cpl_check.get("issues") or []:
            refs = [norm_designator(r) for r in issue.designators if _clean(r)]
            rule = issue.rule
            ev = {"source": "cpl", "cplRow": issue.row_number, "designators": refs,
                  "reusedFrom": rule}
            if rule == "bom_missing_in_cpl" and pcb_available and any(ref in pcb_refs for ref in refs):
                # BOM 与 PCB 都应贴的位号缺失坐标：统一归入 pcb_missing_in_cpl，避免同一缺陷两条报告
                evaluated.add("pcb_missing_in_cpl")
                for ref in refs:
                    if ref not in pcb_refs:
                        continue
                    if ("pcb_missing_in_cpl", ref) in reported_pairs:
                        continue
                    reported_pairs.add(("pcb_missing_in_cpl", ref))
                    add_finding(
                        "pcb_missing_in_cpl", issue.level, [ref],
                        f"PCB/BOM 应贴器件 {ref} 未出现在坐标文件里：{issue.message}",
                        issue.suggestion, column="cpl", evidence=ev, reused=True, row=issue.row_number,
                    )
                reused_rules["pcb_missing_in_cpl"] += 1
                remaining = [r for r in refs if r not in pcb_refs]
                if not remaining:
                    continue
                refs = remaining
                ev = dict(ev, designators=refs)
            if rule == "cpl_missing_in_bom" and pcb_available and refs:
                # 如果坐标位号在 PCB 中也不存在，归入 cpl_missing_in_pcb；否则保留原 BOM 关联检查
                missing_pcb = [r for r in refs if r not in pcb_refs]
                if missing_pcb:
                    evaluated.add("cpl_missing_in_pcb")
                    for ref in missing_pcb:
                        if ("cpl_missing_in_pcb", ref) in reported_pairs:
                            continue
                        reported_pairs.add(("cpl_missing_in_pcb", ref))
                        add_finding(
                            "cpl_missing_in_pcb", "Error", [ref],
                            f"坐标文件位号 {ref} 在 PCB 元件清单中找不到对应元件，可能坐标文件来自旧版本或位号不一致。",
                            "确认坐标文件与 PCB 是否为同一版本；重新从 PCB 导出坐标文件。",
                            column="pcb", evidence=ev, reused=True, row=issue.row_number,
                        )
                    reused_rules["cpl_missing_in_pcb"] += 1
                    if len(missing_pcb) == len(set(refs)):
                        continue
            reused_rules[rule] += 1
            add_finding(
                rule, issue.level, refs, issue.message, issue.suggestion,
                column="cpl" if rule not in {"variant_mismatch"} else "cpl",
                evidence=ev, reused=True, row=issue.row_number,
            )

    # ---- 1. schematic_missing_in_bom ----
    if "schematic_missing_in_bom" in enabled_rules:
        if sch_available:
            evaluated.add("schematic_missing_in_bom")
            for ref, comps in sorted(sch_refs.items()):
                if ref in bom_refs:
                    continue
                first = comps[0]
                role = infer_role(ref, "", first.get("footprint", ""), "", first.get("value", ""),
                                  first.get("addIntoBom"))
                if first.get("addIntoBom") is False:
                    continue
                if first.get("addIntoBom") is True or role == ROLE_ELECTRICAL:
                    add_finding(
                        "schematic_missing_in_bom", "Error", [ref],
                        f"原理图器件 {ref}（{first.get('value') or first.get('footprint') or '无值'}）未进入 BOM，可能漏采购或未加入 BOM。",
                        "确认该器件是否应采购；若是，请在 EDA 中勾选加入 BOM 并重新导出。",
                        column="bom",
                        evidence={"schematic": {"sheet": first.get("page") or first.get("sheetId"), "value": first.get("value", ""),
                                                "footprint": first.get("footprint", ""), "addIntoBom": first.get("addIntoBom")},
                                  "bom": None},
                    )
        else:
            skip("schematic_missing_in_bom", "缺少原理图数据")
        if "schematic_missing_in_bom" not in enabled_rules:
            skip("schematic_missing_in_bom", "当前检查模板未启用")

    # ---- 2. bom_missing_in_schematic ----
    if "bom_missing_in_schematic" in enabled_rules:
        if sch_available and bom_available:
            evaluated.add("bom_missing_in_schematic")
            for ref in sorted(bom_refs):
                if ref in sch_refs:
                    continue
                if role_of(ref) != ROLE_ELECTRICAL:
                    continue
                row = (bom_refs[ref][0] or {}).get("rowNumber", 0)
                add_finding(
                    "bom_missing_in_schematic", "Warning", [ref],
                    f"BOM 位号 {ref} 在原理图中找不到对应器件，可能 BOM 来自旧版本、位号被修改或原理图未同步。",
                    "确认 BOM 与原理图版本是否一致；对照原理图检查位号或重新导出 BOM。",
                    column="schematic", row=row,
                    evidence={"bom": {"row": row, "value": (bom_refs[ref][0] or {}).get("value", "")}, "schematic": None},
                )
        else:
            skip("bom_missing_in_schematic", "缺少原理图或 BOM 数据")

    # ---- 3. schematic_missing_in_pcb ----
    if "schematic_missing_in_pcb" in enabled_rules:
        if sch_available and pcb_available:
            evaluated.add("schematic_missing_in_pcb")
            for ref in sorted(sch_refs):
                if ref in pcb_refs:
                    continue
                first = sch_refs[ref][0]
                role = infer_role(ref, "", first.get("footprint", ""), "", first.get("value", ""),
                                  first.get("addIntoBom"))
                if role == ROLE_ELECTRICAL and first.get("addIntoBom") is not False:
                    add_finding(
                        "schematic_missing_in_pcb", "Error", [ref],
                        f"原理图器件 {ref} 未出现在 PCB 元件清单，可能 PCB 尚未同步或器件未布局。",
                        "在 EDA 中执行原理图到 PCB 的更新，确认器件已布局后重新导出 PCB 元件清单。",
                        column="pcb",
                        evidence={"schematic": {"value": first.get("value", ""), "footprint": first.get("footprint", "")},
                                  "pcb": None},
                    )
        else:
            skip("schematic_missing_in_pcb", "缺少原理图或 PCB 数据")

    # ---- 4. pcb_missing_in_schematic ----
    if "pcb_missing_in_schematic" in enabled_rules:
        if sch_available and pcb_available:
            evaluated.add("pcb_missing_in_schematic")
            for ref in sorted(pcb_refs):
                if ref in sch_refs:
                    continue
                first = pcb_refs[ref][0]
                role = role_of(ref)
                if role == ROLE_UNKNOWN:
                    role = infer_role(ref, "", first.get("footprint", ""), "", first.get("value", ""))
                if role == ROLE_ELECTRICAL:
                    add_finding(
                        "pcb_missing_in_schematic", "Warning", [ref],
                        f"PCB 存在无法关联到原理图的电气元件 {ref}（封装 {first.get('footprint') or '未知'}），需确认是否人为添加或版本不一致。",
                        "核对原理图是否有对应器件；若为 PCB 单独添加的元件，请说明来源并确认是否进入 BOM。",
                        column="schematic",
                        evidence={"pcb": {"footprint": first.get("footprint", ""), "layer": first.get("layer", "")},
                                  "schematic": None},
                    )
        else:
            skip("pcb_missing_in_schematic", "缺少原理图或 PCB 数据")

    # ---- 5. schematic_pcb_package_mismatch ----
    if "schematic_pcb_package_mismatch" in enabled_rules:
        if sch_available and pcb_available:
            evaluated.add("schematic_pcb_package_mismatch")
            for ref in sorted(set(sch_refs) & set(pcb_refs)):
                sch_fp = next((c.get("footprint") for c in sch_refs[ref] if _clean(c.get("footprint"))), "")
                pcb_fp = next((c.get("footprint") for c in pcb_refs[ref] if _clean(c.get("footprint"))), "")
                if sch_fp and pcb_fp and not _packages_compatible(sch_fp, pcb_fp):
                    add_finding(
                        "schematic_pcb_package_mismatch", "Error", [ref],
                        f"位号 {ref} 原理图封装为「{sch_fp}」，PCB 封装为「{pcb_fp}」，可能器件封装未同步或选错。",
                        "在 EDA 中重新从原理图更新 PCB 封装；若为不同封装，请确认是否需要更换器件。",
                        column="pcb",
                        evidence={"schematic": {"footprint": sch_fp}, "pcb": {"footprint": pcb_fp}},
                    )
        else:
            skip("schematic_pcb_package_mismatch", "缺少原理图或 PCB 数据")

    # ---- 6. schematic_bom_value_mismatch ----
    if "schematic_bom_value_mismatch" in enabled_rules:
        if sch_available and bom_available:
            evaluated.add("schematic_bom_value_mismatch")
            for ref in sorted(set(sch_refs) & set(bom_refs)):
                sch_val = next((c.get("value") for c in sch_refs[ref] if _clean(c.get("value"))), "")
                bom_row = bom_refs[ref][0] or {}
                # P1-01：BOM 显式有 Value 列但为空时，Comment 往往是 MPN/料号/模板占位符（如 {Manufacturer Part!}），
                # 不能回退成参数值去和原理图 Value 比较，否则会把字段缺失误报成参数冲突。规则仍保留，
                # 只比较确有 BOM Value 的记录；Comment 仅在 BOM 没有 Value 列时仍按既有逻辑作为值来源。
                if bom_row.get("valueExplicitBlank"):
                    bom_value_blank_refs.append(ref)
                    continue
                bom_val = next((r.get("value") for r in bom_refs[ref] if _clean(r.get("value"))), "")
                if not sch_val or not bom_val:
                    continue
                if not values_equivalent(sch_val, bom_val, designator=ref,
                                          category=str(bom_row.get("category") or "")):
                    row = (bom_refs[ref][0] or {}).get("rowNumber", 0)
                    add_finding(
                        "schematic_bom_value_mismatch", "Error", [ref],
                        f"位号 {ref} 原理图值为「{sch_val}」，BOM 值为「{bom_val}」，参数不一致。",
                        "确认原理图与 BOM 哪个是最新值；若为等效写法可忽略，否则同步修改后重新导出。",
                        column="bom", row=row,
                        evidence={"schematic": {"value": sch_val}, "bom": {"value": bom_val, "row": row}},
                    )
        else:
            skip("schematic_bom_value_mismatch", "缺少原理图或 BOM 数据")

    # ---- 7. pcb_bom_package_mismatch ----
    if "pcb_bom_package_mismatch" in enabled_rules:
        if pcb_available and bom_available:
            evaluated.add("pcb_bom_package_mismatch")
            for ref in sorted(set(pcb_refs) & set(bom_refs)):
                pcb_fp = next((c.get("footprint") for c in pcb_refs[ref] if _clean(c.get("footprint"))), "")
                bom_fp = next((r.get("footprint") for r in bom_refs[ref] if _clean(r.get("footprint"))), "")
                if pcb_fp and bom_fp and not _packages_compatible(pcb_fp, bom_fp):
                    row = (bom_refs[ref][0] or {}).get("rowNumber", 0)
                    add_finding(
                        "pcb_bom_package_mismatch", "Error", [ref],
                        f"位号 {ref} PCB 封装为「{pcb_fp}」，BOM 封装为「{bom_fp}」，可能贴片封装不符。",
                        "核对 BOM 与 PCB 封装是否一致；若只是命名差异（如 C0402 vs 0402）可忽略，否则重新同步导出。",
                        column="bom", row=row,
                        evidence={"pcb": {"footprint": pcb_fp}, "bom": {"footprint": bom_fp, "row": row}},
                    )
        else:
            skip("pcb_bom_package_mismatch", "缺少 PCB 或 BOM 数据")

    # ---- 8. pcb_missing_in_cpl（补充 PCB 独有位号；与已有 CPL 规则去重） ----
    if "pcb_missing_in_cpl" in enabled_rules:
        if pcb_available and cpl_available:
            evaluated.add("pcb_missing_in_cpl")
            for ref in sorted(pcb_refs):
                if ref in cpl_refs:
                    continue
                if ("pcb_missing_in_cpl", ref) in reported_pairs:
                    continue
                role = role_of(ref)
                assembly = assembly_of(ref)
                if role == ROLE_ELECTRICAL and assembly == ASSEMBLY_SMT:
                    reported_pairs.add(("pcb_missing_in_cpl", ref))
                    add_finding(
                        "pcb_missing_in_cpl", "Error", [ref],
                        f"PCB 应贴装元件 {ref} 未出现在坐标文件（CPL），可能贴片漏贴或坐标文件漏导出。",
                        "从 EDA 重新导出坐标文件，确认该位号在 CPL 中；若不贴装请标注 DNP。",
                        column="cpl",
                        evidence={"pcb": {"footprint": (pcb_refs[ref][0] or {}).get("footprint", "")}, "cpl": None},
                    )
        elif not pcb_available:
            skip("pcb_missing_in_cpl", "缺少 PCB 数据")
        elif not cpl_available:
            skip("pcb_missing_in_cpl", "缺少 CPL 坐标文件")

    # ---- 9. cpl_missing_in_pcb（补充 CPL 独有位号） ----
    if "cpl_missing_in_pcb" in enabled_rules:
        if pcb_available and cpl_available:
            evaluated.add("cpl_missing_in_pcb")
            for ref in sorted(cpl_refs):
                if ref in pcb_refs:
                    continue
                if ("cpl_missing_in_pcb", ref) in reported_pairs:
                    continue
                reported_pairs.add(("cpl_missing_in_pcb", ref))
                row = cpl_refs[ref][0].source_row
                add_finding(
                    "cpl_missing_in_pcb", "Error", [ref],
                    f"坐标文件位号 {ref} 在 PCB 元件清单中找不到对应元件，可能坐标文件来自旧版本或位号不一致。",
                    "确认坐标文件与 PCB 是否为同一版本；重新从 PCB 导出坐标文件。",
                    column="pcb", row=row,
                    evidence={"cpl": {"row": row, "layer": cpl_refs[ref][0].layer}, "pcb": None},
                )
        else:
            skip("cpl_missing_in_pcb", "缺少 PCB 或 CPL 数据")

    # ---- 10. pcb_cpl_side_mismatch ----
    if "pcb_cpl_side_mismatch" in enabled_rules:
        if pcb_available and cpl_available:
            evaluated.add("pcb_cpl_side_mismatch")
            for ref in sorted(set(pcb_refs) & set(cpl_refs)):
                pcb_side = _norm_side((pcb_refs[ref][0] or {}).get("layer", ""))
                cpl_row = cpl_refs[ref][0]
                cpl_side = _norm_side(cpl_row.layer)
                if pcb_side and cpl_side and pcb_side != cpl_side:
                    add_finding(
                        "pcb_cpl_side_mismatch", "Error", [ref],
                        f"位号 {ref} 在 PCB 为 {pcb_side} 面，坐标文件为 {cpl_side} 面，贴装面冲突。",
                        "确认坐标文件是否从当前 PCB 导出；重新导出并核对 Top/Bottom 层别。",
                        column="cpl", row=cpl_row.source_row,
                        evidence={"pcb": {"layer": pcb_side}, "cpl": {"layer": cpl_side, "row": cpl_row.source_row}},
                    )
        else:
            skip("pcb_cpl_side_mismatch", "缺少 PCB 或 CPL 数据")

    # ---- 11. pcb_cpl_coordinate_mismatch（v0.6.7 第四轮评审任务 01：快照坐标 ↔ CPL 坐标/旋转/层别） ----
    cpl_snapshot_validation: Dict[str, Any] = {}
    if "pcb_cpl_coordinate_mismatch" in enabled_rules:
        # 核心比对只算一次：/api/consistency、/api/preflight、/api/package 与 CLI 均复用同一结果。
        # BOM 明确标为 DNP/选装/手焊/测试点结构件/0 数量的位号不参与生产坐标核对（任务 02）。
        non_smt_refs = {
            str(ref).upper()
            for it in (items or []) if classify_bom_item(it) != "smt"
            for ref in (getattr(it, "designators", None) or [])
        }
        cpl_snapshot_validation = compare_cpl_to_pcb(
            (norm_snapshot or {}).get("boards") or [], cpl,
            excluded_designators=non_smt_refs,
        )
        if not cpl_available:
            skip("pcb_cpl_coordinate_mismatch", "缺少 CPL 坐标文件")
        elif not pcb_available:
            skip("pcb_cpl_coordinate_mismatch", "缺少 PCB 数据")
        else:
            core_status = str(cpl_snapshot_validation.get("status") or "")
            core_issues = list(cpl_snapshot_validation.get("issues") or [])
            # 位置/旋转/板卡位号歧义归本规则；层别冲突由 pcb_cpl_side_mismatch 报，
            # 重复位号/非法坐标/缺位号由 check_bom_cpl 复用规则报，避免同一缺陷重复计数。
            rule_codes = {"position_mismatch", "rotation_mismatch", "ambiguous_designator", "board_designator_mismatch"}
            rule_issues = [i for i in core_issues if i.get("code") in rule_codes]
            if rule_issues:
                evaluated.add("pcb_cpl_coordinate_mismatch")
                for it in rule_issues:
                    ref = _clean(it.get("designator"))
                    ev = dict(it.get("evidence") or {})
                    row_no = int((ev.get("cpl") or {}).get("row") or ev.get("cplRow") or 0)
                    evidence = {
                        "code": it.get("code"),
                        "board": it.get("board") or ev.get("board") or "",
                        "toleranceMm": (cpl_snapshot_validation.get("tolerance") or {}).get("positionMm"),
                        "rotationToleranceDeg": (cpl_snapshot_validation.get("tolerance") or {}).get("rotationDeg"),
                        "toleranceSource": (cpl_snapshot_validation.get("tolerance") or {}).get("source"),
                        **ev,
                    }
                    add_finding(
                        "pcb_cpl_coordinate_mismatch", "Error", [ref] if ref else [],
                        it.get("message") or f"位号 {ref} 与坐标文件不一致，超过位置/旋转容差。",
                        COORDINATE_MISMATCH_SUGGESTION,
                        column="cpl", row=row_no, evidence=evidence,
                    )
            elif core_status == "PASSED":
                evaluated.add("pcb_cpl_coordinate_mismatch")
            elif core_status == "FAILED":
                # 只有层别/重复位号/非法坐标/缺位号等既有规则已覆盖的阻塞项：不重复报 Error
                skip("pcb_cpl_coordinate_mismatch", "坐标与旋转无新增不一致；其余不一致已由既有 CPL/PCB 规则报告")
            else:  # UNVERIFIED / NOT_APPLICABLE
                skip("pcb_cpl_coordinate_mismatch",
                     _clean(cpl_snapshot_validation.get("reason")) or "未能完成快照↔CPL 坐标一致性校验")

    # ---- 12. assembly_variant_mismatch ----
    if "assembly_variant_mismatch" in enabled_rules:
        variant_declared: Dict[str, str] = {}
        if norm_snapshot and _clean(norm_snapshot.get("variant")):
            variant_declared["工程快照"] = _clean(norm_snapshot.get("variant"))
        for src in ("bom", "schematic", "pcb", "cpl", "catalog"):
            v = _clean((meta.get(src) or {}).get("variant"))
            if v:
                variant_declared[src.upper() if src != "catalog" else "采购目录"] = v
        if not variant_declared:
            skip("assembly_variant_mismatch", "缺少装配版本信息")
        else:
            evaluated.add("assembly_variant_mismatch")
            distinct = {_norm_variant(v) for v in variant_declared.values()}
            if len(distinct) > 1:
                add_finding(
                    "assembly_variant_mismatch", "Error", [],
                    "工程与来源文件声明的装配版本不一致：" + "，".join(f"{k}={v}" for k, v in variant_declared.items()),
                    "确认本次打样/生产对应的装配变体，重新从同一版本导出 BOM、PCB 与坐标文件。",
                    evidence={"declared": variant_declared},
                )
    # ---- 13. manufacturing_revision_mismatch ----
    if "manufacturing_revision_mismatch" in enabled_rules:
        rev_declared: Dict[str, str] = {}
        if norm_snapshot and _clean(norm_snapshot.get("revision")):
            rev_declared["工程快照"] = _clean(norm_snapshot.get("revision"))
        for src in ("bom", "schematic", "pcb", "cpl", "catalog"):
            v = _clean((meta.get(src) or {}).get("revision"))
            if v:
                rev_declared[src.upper() if src != "catalog" else "采购目录"] = v
        if not rev_declared:
            skip("manufacturing_revision_mismatch", "缺少生产版本/修订信息")
        else:
            evaluated.add("manufacturing_revision_mismatch")
            distinct = {v.strip().upper() for v in rev_declared.values()}
            if len(distinct) > 1:
                add_finding(
                    "manufacturing_revision_mismatch", "Error", [],
                    "生产文件版本与工程修订不一致：" + "，".join(f"{k}={v}" for k, v in rev_declared.items()),
                    "确认工程与生产文件是否属于同一次修订；从当前工程重新导出 BOM/CPL，并更新来源文件元数据。",
                    evidence={"declared": rev_declared},
                )

    # ---- 14. source_document_stale ----
    if "source_document_stale" in enabled_rules:
        if not has_explicit_meta:
            skip("source_document_stale", "缺少来源文件元数据（revision/generatedAt/snapshotDigest）")
        else:
            evaluated.add("source_document_stale")
            snap_ts = _parse_ts((norm_snapshot or {}).get("generatedAt"))
            snap_digest = _clean((norm_snapshot or {}).get("digest"))
            for src in ("bom", "schematic", "pcb", "cpl", "catalog"):
                m = meta.get(src) or {}
                if not m:
                    continue
                reasons: List[str] = []
                if m.get("stale") in (True, 1, "1", "true", "True", "TRUE"):
                    reasons.append("来源标记为过期")
                if m.get("snapshotDigest") and snap_digest and _clean(m.get("snapshotDigest")) != snap_digest:
                    reasons.append(f"快照摘要 {m.get('snapshotDigest')} 与当前工程 {snap_digest} 不一致")
                src_ts = _parse_ts(m.get("generatedAt"))
                if not reasons and src_ts and snap_ts and src_ts < snap_ts:
                    reasons.append(f"生成时间 {m.get('generatedAt')} 早于工程快照 {norm_snapshot.get('generatedAt')}")
                if reasons:
                    add_finding(
                        "source_document_stale", "Warning", [],
                        f"来源文件 {src.upper()} 可能来自旧工程快照：{'；'.join(reasons)}。",
                        "确认该文件是否由当前工程版本重新导出；重新导出后再执行联合检查。",
                        column=src if src in {"bom", "schematic", "pcb", "cpl"} else "",
                        evidence={"source": src, "reasons": reasons, "meta": dict(m)},
                    )

    # ---- 15. component_identity_ambiguous ----
    if "component_identity_ambiguous" in enabled_rules:
        if norm_snapshot and instances and (sch_available or pcb_available):
            evaluated.add("component_identity_ambiguous")
            ambiguous_reasons: Dict[str, List[str]] = {}
            for ref, insts in by_designator.items():
                boards = sorted({i.get("board") or "（未命名板）" for i in insts})
                if len(insts) > 1 or len(boards) > 1:
                    ambiguous_reasons.setdefault(ref, []).append(
                        f"位号出现在多个板/多个实例：{'、'.join(boards)}"
                    )
                for inst in insts:
                    flags = set(inst.get("flags") or [])
                    if "multiple_schematic_candidates" in flags:
                        ambiguous_reasons.setdefault(ref, []).append("同一板原理图存在多个同名器件")
                    if "multiple_pcb_candidates" in flags:
                        ambiguous_reasons.setdefault(ref, []).append("同一板 PCB 存在多个同名器件")
                    if flags & {"component_identity_ambiguous"} and len(insts) == 1 and len(inst.get("schematicCandidates") or []) <= 1 and len(inst.get("pcbCandidates") or []) <= 1:
                        ambiguous_reasons.setdefault(ref, []).append("实例被标记为身份歧义")
            for ref, reasons in sorted(ambiguous_reasons.items()):
                uniq = list(dict.fromkeys(reasons))
                add_finding(
                    "component_identity_ambiguous", "Warning", [ref],
                    f"位号 {ref} 的元件实例关联存在歧义：{'；'.join(uniq)}，请确认具体板卡/器件后再处理。",
                    "按板卡拆分 BOM 或删除重复器件；多板工程建议分别核对每块板。",
                    evidence={"designator": ref, "reasons": uniq,
                              "boards": sorted({i.get("board") for i in by_designator.get(ref, [])}),
                              "instanceIds": [i.get("instanceId") for i in by_designator.get(ref, [])]},
                )
        else:
            skip("component_identity_ambiguous", "缺少工程快照数据")

    # 禁用模板规则补充跳过原因
    for rule in CONSISTENCY_RULES:
        if rule not in enabled_rules and rule not in evaluated:
            skipped.setdefault(rule, "当前检查模板未启用")

    # ------------------------------------------------------------------
    # 采购核对结果映射到矩阵（不重复进 15 条规则计数）
    # ------------------------------------------------------------------
    verify_by_ref: Dict[str, List[Dict[str, Any]]] = {}
    verify_findings: List[Dict[str, Any]] = []
    if verify_result is not None:
        for row in verify_result.get("items") or []:
            for ref in row.get("designators") or []:
                verify_by_ref.setdefault(norm_designator(ref), []).append(row)
        verify_findings = list(verify_result.get("findings") or [])
    proc_error_refs: set = set()
    proc_warn_refs: set = set()
    for f in verify_findings:
        refs = [norm_designator(r) for r in f.get("designators") or []]
        if f.get("level") == "Error":
            proc_error_refs.update(refs)
        elif f.get("level") == "Warning":
            proc_warn_refs.update(refs)

    def procurement_cell(ref: str, role: str) -> str:
        if role != ROLE_ELECTRICAL:
            return "—"
        if not catalog_available:
            return "?"
        if ref in proc_error_refs:
            return "✗"
        items_v = verify_by_ref.get(ref) or []
        if not items_v:
            return "?"
        statuses = {str(it.get("status") or "") for it in items_v}
        if "mismatch" in statuses:
            return "✗"
        if ref in proc_warn_refs or (statuses & {"warning", "incomplete", "not_in_catalog", "ambiguous_identity", "no_part_number"}):
            return "?"
        if "match" in statuses:
            return "✓"
        if statuses <= {"skipped_dnp", "skipped_non_passive", ""}:
            return "—"
        return "?"

    # ------------------------------------------------------------------
    # 一致性矩阵
    # ------------------------------------------------------------------
    all_refs = sorted(set(bom_refs) | set(sch_refs) | set(pcb_refs) | set(cpl_refs) | set(verify_by_ref))
    matrix: List[Dict[str, Any]] = []
    cell_counts: Dict[str, Counter] = {k: Counter() for k in ("schematic", "pcb", "bom", "cpl", "procurement")}
    for ref in all_refs:
        insts = by_designator.get(ref) or []
        role = role_of(ref)
        assembly = assembly_of(ref) or infer_assembly(role=role)
        boards = sorted({i.get("board") for i in insts if i.get("board")})
        findings_here = [f for f in issues if ref in (f.get("designators") or [])]
        rules_here = list(dict.fromkeys(f["rule"] for f in findings_here))

        if ref in sch_refs:
            sch_cell = "✓"
        elif role == ROLE_ELECTRICAL and (ref in pcb_refs or ref in bom_refs):
            sch_cell = "✗" if sch_available else "?"
        elif role == ROLE_ELECTRICAL:
            # 只在 CPL/采购结果出现、工程中本来没有的位号：无法判断原理图应有，标缺数据
            sch_cell = "?" if sch_available else "?"
        else:
            sch_cell = "—"

        if ref in pcb_refs:
            pcb_cell = "✓"
        elif role == ROLE_ELECTRICAL and ref in sch_refs:
            pcb_cell = "✗" if pcb_available else "?"
        elif role == ROLE_ELECTRICAL:
            pcb_cell = "?" if (not pcb_available or (sch_available and ref not in sch_refs)) else "✗"
        else:
            pcb_cell = "—"

        if ref in bom_refs:
            bom_cell = "✓"
        elif role == ROLE_ELECTRICAL:
            if sch_available and ref in sch_refs:
                bom_cell = "✗"
            elif pcb_available and ref in pcb_refs:
                bom_cell = "✗"
            else:
                bom_cell = "?"
        else:
            bom_cell = "—"

        if ref in cpl_refs:
            cpl_cell = "✓"
        elif role == ROLE_ELECTRICAL and assembly == ASSEMBLY_SMT and ref in (bom_refs or pcb_refs):
            cpl_cell = "✗" if cpl_available else "?"
        elif role == ROLE_ELECTRICAL and assembly == ASSEMBLY_SMT:
            cpl_cell = "?" if cpl_available else "?"
        else:
            cpl_cell = "—"

        proc_cell = procurement_cell(ref, role)
        cells = {"schematic": sch_cell, "pcb": pcb_cell, "bom": bom_cell,
                 "cpl": cpl_cell, "procurement": proc_cell}

        # 用实际发现覆盖对应列，保证“有问题的地方显示 ✗/?”
        for f in findings_here:
            col = f.get("column") or CONSISTENCY_RULES.get(f["rule"], {}).get("column", "")
            if col in cells and col != "procurement":
                cells[col] = "✗" if f.get("level") == "Error" else "?"
        # 非电气角色若出现在 CPL 且被现有 CPL 规则报告，已在 cpl 列覆盖为 ? 或 ✗

        for key, val in cells.items():
            cell_counts[key][val] += 1

        if findings_here:
            labels = []
            for f in findings_here:
                short = RULE_SHORT_LABELS.get(f["rule"]) or f.get("ruleTitle") or f["rule"]
                if short not in labels:
                    labels.append(short)
            result = "；".join(labels[:2]) + ("…" if len(labels) > 2 else "")
        elif role != ROLE_ELECTRICAL:
            result = role if role != ROLE_UNKNOWN else "未识别"
        elif "?" in (sch_cell, pcb_cell, bom_cell, cpl_cell):
            result = "数据不完整"
        elif proc_cell == "?":
            result = "采购核对缺少目录/未完成"
        else:
            result = "正常"

        matrix.append({
            "designator": ref,
            "role": role,
            "assembly": assembly,
            "boards": boards,
            "cells": cells,
            "result": result,
            "rules": rules_here,
            "instanceIds": [i.get("instanceId") for i in insts],
        })

    # ------------------------------------------------------------------
    # 结论与检查项总清单
    # ------------------------------------------------------------------
    counts_counter = Counter(f.get("level") or "Info" for f in issues)
    counts = {"Error": counts_counter.get("Error", 0),
              "Warning": counts_counter.get("Warning", 0),
              "Info": counts_counter.get("Info", 0)}

    check_groups = [
        ("bom_schematic", "原理图 ↔ BOM 核对",
         ["schematic_missing_in_bom", "bom_missing_in_schematic", "schematic_bom_value_mismatch"],
         ["bom", "schematic"]),
        ("sch_pcb", "原理图 ↔ PCB 同步与封装",
         ["schematic_missing_in_pcb", "pcb_missing_in_schematic", "schematic_pcb_package_mismatch",
          "component_identity_ambiguous"],
         ["schematic", "pcb"]),
        ("pcb_bom", "PCB ↔ BOM 封装核对",
         ["pcb_bom_package_mismatch"], ["pcb", "bom"]),
        ("cpl", "PCB/BOM ↔ CPL 贴装一致性",
         ["pcb_missing_in_cpl", "cpl_missing_in_pcb", "pcb_cpl_side_mismatch",
          "pcb_cpl_coordinate_mismatch"], ["cpl"]),
        ("version", "装配版本、生产版本与来源时效",
         ["assembly_variant_mismatch", "manufacturing_revision_mismatch", "source_document_stale"],
         ["bom"]),
        ("procurement", "采购参数核对", [], ["catalog"]),
    ]
    checklist: List[Dict[str, Any]] = []
    for key, label, group_rules, group_sources in check_groups:
        group_findings = [f for f in issues if f["rule"] in group_rules]
        g_errors = sum(1 for f in group_findings if f["level"] == "Error")
        g_warnings = sum(1 for f in group_findings if f["level"] == "Warning")
        missing_req = [s for s in group_sources if s in profile_cfg["requiredSources"] and not sources[s]["available"]]
        missing_opt = [s for s in group_sources if not sources[s]["available"]]
        if key == "procurement":
            g_errors = sum(1 for f in verify_findings if f.get("level") == "Error")
            g_warnings = sum(1 for f in verify_findings if f.get("level") == "Warning")
            group_findings = verify_findings
        if g_errors:
            status = "failed"
            message = f"{g_errors} 个阻塞问题"
        elif g_warnings:
            status = "review"
            message = f"{g_warnings} 个需人工确认事项"
        elif missing_req:
            status = "missing"
            message = "缺少必需数据：" + "、".join(_SOURCE_LABELS[s] for s in missing_req)
            if missing_opt:
                message += "；未提供：" + "、".join(_SOURCE_LABELS[s] for s in missing_opt)
        elif missing_opt:
            status = "skipped"
            message = "未提供数据：" + "、".join(_SOURCE_LABELS[s] for s in missing_opt)
        elif key == "version" and not any(r in evaluated for r in group_rules):
            status = "skipped"
            message = "未提供来源元数据/修订/变体信息"
        else:
            status = "passed"
            message = "通过"
        checklist.append({
            "key": key, "label": label, "status": status,
            "issueCount": len(group_findings),
            "errorCount": g_errors, "warningCount": g_warnings,
            "requiredSources": [s for s in group_sources if s in profile_cfg["requiredSources"]],
            "missingSources": missing_req, "message": message,
        })
    check_counts = {k: sum(1 for c in checklist if c["status"] == k)
                    for k in ("passed", "failed", "review", "missing", "skipped")}

    required_missing = [s for s in profile_cfg["requiredSources"] if not sources[s]["available"]]
    states: List[str] = []
    if counts["Error"]:
        states.append("BLOCKED")
    if required_missing:
        states.append("INCOMPLETE")
    if counts["Warning"]:
        states.append("REVIEW")
    if not states:
        states.append("PASS")
    status = states[0]
    if status == "BLOCKED":
        summary_text = f"存在 {counts['Error']} 个阻塞问题"
        if required_missing:
            summary_text += "，同时缺少必需数据：" + "、".join(_SOURCE_LABELS[s] for s in required_missing)
    elif status == "INCOMPLETE":
        summary_text = "缺少必需数据：" + "、".join(_SOURCE_LABELS[s] for s in required_missing)
    elif status == "REVIEW":
        summary_text = f"存在 {counts['Warning']} 个需人工确认事项"
    else:
        summary_text = "当前配置范围内必需检查已完成并满足策略"

    conclusion = {
        "status": status,
        "states": states,
        "summary": summary_text,
        "blockingCount": counts["Error"],
        "reviewCount": counts["Warning"],
        "requiredMissing": required_missing,
        "checklistCounts": check_counts,
        "disclaimer": _DISCLAIMER,
    }

    # ------------------------------------------------------------------
    # 规则证据 / 未通过规则 / 不通过项
    # ------------------------------------------------------------------
    rule_evidence: List[Dict[str, Any]] = []
    for rule, meta_rule in CONSISTENCY_RULES.items():
        rel = [f for f in issues if f["rule"] == rule]
        entry = {
            "rule": rule,
            "ruleTitle": meta_rule["title"],
            "level": meta_rule["level"],
            "description": meta_rule["description"],
            "evaluated": rule in evaluated,
            "skippedReason": skipped.get(rule, ""),
            "findingsCount": len(rel),
            "passed": bool(rule in evaluated and not rel),
            "designators": sorted({ref for f in rel for ref in f.get("designators") or []}),
            "samples": [
                {"findingId": f.get("findingId"), "level": f.get("level"),
                 "designators": f.get("designators"), "message": f.get("message"),
                 "evidence": f.get("evidence") or {}}
                for f in rel[:5]
            ],
        }
        rule_evidence.append(entry)
    failed_rule_evidence = [r for r in rule_evidence if r["findingsCount"] > 0]
    passed_rules = [r["rule"] for r in rule_evidence if r["passed"]]
    skipped_rules = [{"rule": r["rule"], "ruleTitle": r["ruleTitle"], "reason": r["skippedReason"]}
                     for r in rule_evidence if not r["evaluated"]]

    proc_summary: Dict[str, Any] = {}
    if verify_result is not None:
        proc_summary = {
            "available": True,
            "verificationId": verify_result.get("verificationId", ""),
            "summary": verify_result.get("summary") or {},
            "metrics": (verify_result.get("summary") or {}).get("metrics") or {},
            "findings": verify_findings,
            "findingCount": len(verify_findings),
        }
    else:
        proc_summary = {"available": False, "verificationId": "", "summary": {}, "metrics": {},
                        "findings": [], "findingCount": 0}

    roles_summary: Dict[str, int] = {}
    assembly_summary: Dict[str, int] = {}
    for row in matrix:
        roles_summary[row["role"]] = roles_summary.get(row["role"], 0) + 1
        assembly_summary[row["assembly"]] = assembly_summary.get(row["assembly"], 0) + 1

    variant_declared: Dict[str, str] = {}
    if norm_snapshot and norm_snapshot.get("variant"):
        variant_declared["工程快照"] = norm_snapshot.get("variant")
    for src in ("bom", "schematic", "pcb", "cpl", "catalog"):
        v = _clean((meta.get(src) or {}).get("variant"))
        if v:
            variant_declared[src.upper() if src != "catalog" else "采购目录"] = v
    revision_declared: Dict[str, str] = {}
    if norm_snapshot and norm_snapshot.get("revision"):
        revision_declared["工程快照"] = norm_snapshot.get("revision")
    for src in ("bom", "schematic", "pcb", "cpl", "catalog"):
        v = _clean((meta.get(src) or {}).get("revision"))
        if v:
            revision_declared[src.upper() if src != "catalog" else "采购目录"] = v

    return {
        "schemaVersion": CONSISTENCY_VERSION,
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "profile": profile_key,
        "profileLabel": profile_cfg["label"],
        "profileConfig": {
            "label": profile_cfg["label"],
            "requiredSources": list(profile_cfg["requiredSources"]),
            "enabledRules": list(profile_cfg["enabledRules"]),
            "description": profile_cfg["description"],
        },
        "projectName": (norm_snapshot or {}).get("projectName") or bom_name or "",
        "projectId": (norm_snapshot or {}).get("projectId") or "",
        "snapshotDigest": (norm_snapshot or {}).get("digest") or "",
        "variant": (norm_snapshot or {}).get("variant") or "",
        "revision": (norm_snapshot or {}).get("revision") or "",
        "variantsDeclared": variant_declared,
        "revisionsDeclared": revision_declared,
        "sources": sources,
        "counts": counts,
        "issues": issues,
        "matrix": matrix,
        "matrixSummary": {k: dict(v) for k, v in cell_counts.items()},
        "roles": roles_summary,
        "assemblies": assembly_summary,
        "rules": rule_evidence,
        "rulesEvaluated": [r["rule"] for r in rule_evidence if r["evaluated"]],
        "rulesSkipped": skipped_rules,
        "failedRules": failed_rule_evidence,
        "passedRules": passed_rules,
        "reusedCplRules": [
            {"rule": rule, "ruleTitle": CPL_RULE_TITLES.get(rule) or ("PCB 与 CPL 缺失对应" if rule in CONSISTENCY_RULES else rule),
             "count": int(count)}
            for rule, count in sorted(reused_rules.items())
        ],
        "procurement": proc_summary,
        # v0.6.7 第四轮评审任务 01：独立的 CPL↔快照坐标一致性结果（PASSED/FAILED/UNVERIFIED/NOT_APPLICABLE）
        "cplSnapshotValidation": snapshot_validation_summary(cpl_snapshot_validation),
        # P1-01：BOM 显式 Value 列为空、Comment 回退值未参与参数比较的位号（透明记录，不静默）
        "bomValueBlankDesignators": sorted(set(bom_value_blank_refs)),
        "conclusion": conclusion,
        "checklist": checklist,
        "checklistCounts": check_counts,
        "evidence": {
            "ruleEvidence": rule_evidence,
            "failedRuleEvidence": failed_rule_evidence,
            "failedItems": [
                {"findingId": f.get("findingId"), "rule": f["rule"], "level": f["level"],
                 "designators": f.get("designators") or [], "message": f["message"],
                 "evidence": f.get("evidence") or {}}
                for f in issues
            ],
        },
        "indexSummary": index.get("summary") or {},
    }


def check_consistency_files(
    bom_path: str | Path,
    *,
    snapshot_path: Optional[str | Path] = None,
    pcb_path: Optional[str | Path] = None,
    cpl_path: Optional[str | Path] = None,
    catalog_path: Optional[str | Path] = None,
    meta_path: Optional[str | Path] = None,
    profile: str = "strict",
    variant: str = "",
    revision: str = "",
) -> Dict[str, Any]:
    """CLI 便捷入口：读取 BOM/快照/PCB 导出/CPL/目录并执行联合检查。"""
    from .io import load_bom
    from .verify import ParameterCatalog, verify_bom_file

    bom_file = Path(bom_path)
    items = load_bom(bom_file)

    snapshot: Optional[Dict[str, Any]] = None
    if snapshot_path:
        sp = Path(snapshot_path)
        snapshot = json.loads(sp.read_text(encoding="utf-8-sig"))
        if not isinstance(snapshot, dict):
            raise ValueError("工程快照应为 JSON 对象（project-snapshot 导出格式）")
    pcb_export: Optional[Dict[str, Any]] = None
    if pcb_path:
        pcb_export = parse_pcb_export(Path(pcb_path))

    parsed_cpl: Optional[CplParseResult] = None
    if cpl_path:
        parsed_cpl = parse_cpl(Path(cpl_path))

    verify_result: Optional[Dict[str, Any]] = None
    if catalog_path:
        catalog = ParameterCatalog.from_file(catalog_path)
        verify_result = verify_bom_file(bom_file, catalog)

    raw_meta: Dict[str, Any] = {}
    if meta_path:
        mp = Path(meta_path)
        obj = json.loads(mp.read_text(encoding="utf-8-sig"))
        if not isinstance(obj, dict):
            raise ValueError("来源元数据 meta.json 应为 JSON 对象")
        raw_meta = obj
    # 自动读取各输入文件同名的 .meta.json（可选），再与显式 meta 合并
    for src, path in (("bom", bom_path), ("snapshot", snapshot_path), ("pcb", pcb_path),
                      ("cpl", cpl_path), ("catalog", catalog_path)):
        if not path:
            continue
        side = _load_sidecar_meta(Path(path))
        if side:
            if src == "snapshot":
                # 快照 sidecar 可同时描述 bom/pcb/cpl 等来源
                for k, v in side.items():
                    if k in {"bom", "schematic", "pcb", "cpl", "catalog"} and isinstance(v, dict):
                        raw_meta.setdefault(k, {**v, **raw_meta.get(k, {})})
            else:
                raw_meta[src] = {**side, **raw_meta.get(src, {})}
    return check_consistency(
        items, snapshot, parsed_cpl, verify_result,
        source_meta=raw_meta, profile=profile, variant=variant, revision=revision,
        bom_name=bom_file.name, pcb_export=pcb_export,
    )


# ---------------------------------------------------------------------------
# 报告生成
# ---------------------------------------------------------------------------

def _md(text: Any) -> str:
    return _clean(text).replace("|", "\\|").replace("\n", " ")


def _fmt_evidence(evidence: Any) -> str:
    if not evidence:
        return "—"
    if isinstance(evidence, dict):
        parts = []
        for k, v in evidence.items():
            if k in {"designators", "reusedFrom"}:
                continue
            if isinstance(v, (dict, list)):
                try:
                    parts.append(f"{k}={json.dumps(v, ensure_ascii=False, sort_keys=True)}")
                except Exception:
                    parts.append(f"{k}={v}")
            else:
                parts.append(f"{k}={v}")
        return "；".join(parts) if parts else json.dumps(evidence, ensure_ascii=False)
    return str(evidence)


def consistency_markdown(result: Dict[str, Any]) -> str:
    """生成 v0.6.3 联合核对报告 Markdown。"""
    conclusion = result.get("conclusion") or {}
    counts = result.get("counts") or {}
    profile_label = result.get("profileLabel") or result.get("profile") or ""
    lines: List[str] = [
        "# EasyBOM 多源工程一致性联合核对报告",
        "",
        f"- 工程：`{result.get('projectName') or '—'}`",
        f"- 检查模板：**{profile_label}**（`{result.get('profile') or ''}`）",
        f"- 装配变体：{result.get('variant') or '—'}；生产版本：{result.get('revision') or '—'}",
        f"- 生成时间：{result.get('generatedAt') or ''}",
        "",
        "## 1. 数据源",
        "",
        "| 数据源 | 状态 | 必需 | 数量 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for src in (result.get("sources") or {}).values():
        state = "已提供" if src.get("available") else "**缺少**"
        note = src.get("reason") or ""
        if src.get("unique") is not None:
            note = f"唯一 位号 {src.get('unique')} 个"
        elif src.get("findings") is not None and src.get("available"):
            note = f"核对问题 {src.get('findings')} 条"
        elif src.get("available") and src.get("boardCount") is not None:
            note = f"板 {src.get('boardCount')} 块"
        lines.append(f"| {src.get('label')} | {state} | {'是' if src.get('required') else '否'} | {src.get('count', 0)} | {_md(note)} |")

    lines.extend([
        "",
        "## 2. 结论与总清单",
        "",
        f"- 结论状态：**{conclusion.get('status', '')}** — {conclusion.get('summary', '')}",
        f"- 同时存在状态：{', '.join(conclusion.get('states') or [])}",
        f"- 问题统计：Error {counts.get('Error', 0)} · Warning {counts.get('Warning', 0)} · Info {counts.get('Info', 0)}",
        f"- 总清单：通过 {result.get('checklistCounts', {}).get('passed', 0)} / 失败 {result.get('checklistCounts', {}).get('failed', 0)} / "
        f"待确认 {result.get('checklistCounts', {}).get('review', 0)} / 缺失 {result.get('checklistCounts', {}).get('missing', 0)} / "
        f"未提供 {result.get('checklistCounts', {}).get('skipped', 0)}",
        "",
        "| 检查项 | 状态 | 问题数 | 必需数据 | 说明 |",
        "|---|---|---|---|---|",
    ])
    status_label = {"passed": "✓ 通过", "failed": "✗ 失败", "review": "! 待确认",
                    "missing": "○ 缺少必需数据", "skipped": "— 未提供/跳过"}
    for c in result.get("checklist") or []:
        req = ", ".join(_SOURCE_LABELS.get(s, s) for s in c.get("requiredSources") or []) or "—"
        lines.append(
            f"| {_md(c.get('label'))} | {status_label.get(c.get('status'), c.get('status'))} | "
            f"{c.get('issueCount', 0)} | {_md(req)} | {_md(c.get('message'))} |"
        )
    lines.extend(["", f"> {conclusion.get('disclaimer', _DISCLAIMER)}", "", "## 3. 问题列表", ""])
    issues = result.get("issues") or []
    if not issues:
        lines.append("未发现跨源一致性问题。")
    else:
        lines.append("| 级别 | 规则 | 位号 | 发现 | 建议 |")
        lines.append("|---|---|---|---|---|")
        for f in issues:
            refs = ", ".join(f.get("designators") or []) or "—"
            lines.append(
                f"| {f.get('level')} | `{f.get('rule')}` | {_md(refs)} | {_md(f.get('message'))} | {_md(f.get('suggestion'))} |"
            )

    lines.extend(["", "## 4. 一致性矩阵", "",
                   "图例：✓ 已识别且符合；✗ 已确认冲突/缺失；? 缺少数据；— 按当前器件角色不适用。", "",
                   "| 位号 | 原理图 | PCB | BOM | CPL | 采购核对 | 角色 | 装配方式 | 结果 |",
                   "|---|---|---|---|---|---|---|---|---|"])
    for row in result.get("matrix") or []:
        c = row.get("cells") or {}
        lines.append(
            f"| {_md(row.get('designator'))} | {c.get('schematic', '—')} | {c.get('pcb', '—')} | "
            f"{c.get('bom', '—')} | {c.get('cpl', '—')} | {c.get('procurement', '—')} | "
            f"{_md(row.get('role'))} | {_md(row.get('assembly'))} | {_md(row.get('result'))} |"
        )

    lines.extend(["", "## 5. BOM / CPL / 采购差异", "", "### 5.1 BOM ↔ CPL 差异（复用现有 CPL 规则）", ""])
    cpl_related = [f for f in issues if f.get("source") == "cpl" or f.get("rule") in {
        "pcb_missing_in_cpl", "cpl_missing_in_pcb", "pcb_cpl_side_mismatch"}]
    if not cpl_related:
        lines.append("未提供 CPL 或未发现 BOM/CPL 差异。")
    else:
        for f in cpl_related:
            refs = ", ".join(f.get("designators") or []) or "—"
            reused = "（复用现有规则）" if f.get("reused") else ""
            lines.append(f"- **[{f.get('level')}] `{f.get('rule')}`**{reused} {refs}：{f.get('message')}")
    proc = result.get("procurement") or {}
    lines.extend(["", "### 5.2 采购参数核对差异", ""])
    if not proc.get("available"):
        lines.append("未提供采购参数目录，矩阵中电气器件的“采购核对”列显示 `?`。")
    else:
        metrics = proc.get("metrics") or {}
        if metrics:
            lines.append(
                f"- 核对指标：身份匹配率 {metrics.get('identity_match_rate', 'N/A')}，"
                f"参数核对完成率 {metrics.get('verification_completion_rate', 'N/A')}，"
                f"参数符合率 {metrics.get('parameter_conformance_rate', 'N/A')}"
            )
        pf = proc.get("findings") or []
        if not pf:
            lines.append("采购参数核对未发现冲突。")
        else:
            lines.append("| 级别 | 规则 | 位号 | 参数 | 要求 | 目录值 | 发现 |")
            lines.append("|---|---|---|---|---|---|---|")
            for f in pf:
                lines.append(
                    f"| {_md(f.get('level'))} | `{_md(f.get('rule'))}` | {_md(', '.join(f.get('designators') or []))} | "
                    f"{_md(f.get('parameter'))} | {_md(f.get('required'))} | {_md(f.get('actual'))} | {_md(f.get('message'))} |"
                )

    lines.extend(["", "## 6. 装配方式与器件角色", "",
                   f"- 变体声明：{json.dumps(result.get('variantsDeclared') or {}, ensure_ascii=False)}",
                   f"- 修订声明：{json.dumps(result.get('revisionsDeclared') or {}, ensure_ascii=False)}",
                   "",
                   "| 器件角色 | 数量 |", "|---|---|"])
    for role, count in sorted((result.get("roles") or {}).items()):
        lines.append(f"| {_md(role)} | {count} |")
    lines.extend(["", "| 装配方式 | 数量 |", "|---|---|"])
    for asm, count in sorted((result.get("assemblies") or {}).items()):
        lines.append(f"| {_md(asm)} | {count} |")

    lines.extend(["", "## 7. 未通过校验规则证据", ""])
    failed_rules = result.get("failedRules") or []
    if not failed_rules:
        lines.append("全部已执行的校验规则均未发现不通过项。")
    else:
        lines.append("| 规则 | 规则名 | 级别 | 位号 | 问题数 | 证据摘要 |")
        lines.append("|---|---|---|---|---|---|")
        for r in failed_rules:
            sample = r.get("samples") or []
            ev_text = " ； ".join(_md(f"{s.get('designators')}: {_fmt_evidence(s.get('evidence'))}") for s in sample[:2]) or "—"
            lines.append(
                f"| `{r.get('rule')}` | {_md(r.get('ruleTitle'))} | {r.get('level')} | "
                f"{_md(', '.join(r.get('designators') or []) or '—')} | {r.get('findingsCount', 0)} | {ev_text} |"
            )
        skipped = result.get("rulesSkipped") or []
        if skipped:
            lines.extend(["", "未执行的规则（数据缺失或模板未启用）：", ""])
            for s in skipped:
                lines.append(f"- `{s.get('rule')}`（{s.get('ruleTitle')}）：{s.get('reason')}")

    lines.extend(["", "## 8. 不通过项证据", ""])
    if not issues:
        lines.append("无。")
    else:
        for f in issues:
            refs = ", ".join(f.get("designators") or [])
            lines.append(f"- **[{f.get('level')}] `{f.get('rule')}` {('· ' + refs) if refs else ''}**：{f.get('message')}")
            lines.append(f"  - 证据：{_fmt_evidence(f.get('evidence'))}")

    lines.extend(["", "## 9. 全部校验规则总清单", "",
                   "| 规则 | 规则名 | 级别 | 是否执行 | 问题数 | 跳过原因 |",
                   "|---|---|---|---|---|---|"])
    for r in result.get("rules") or []:
        lines.append(
            f"| `{r.get('rule')}` | {_md(r.get('ruleTitle'))} | {r.get('level')} | "
            f"{'是' if r.get('evaluated') else '否'} | {r.get('findingsCount', 0)} | {_md(r.get('skippedReason') or '—')} |"
        )
    reused = result.get("reusedCplRules") or []
    if reused:
        lines.extend(["", "复用的现有 CPL 规则：", ""])
        for r in reused:
            lines.append(f"- `{r.get('rule')}`（{r.get('ruleTitle')}）：{r.get('count')} 条")
    lines.extend(["", "---", f"> {conclusion.get('disclaimer', _DISCLAIMER)}", ""])
    return "\n".join(lines)


def consistency_html(result: Dict[str, Any]) -> str:
    """把联合核对结果渲染成独立 HTML（不依赖外部资源）。"""
    md = consistency_markdown(result)
    out: List[str] = []
    in_table = False
    in_list = False
    for raw in md.splitlines():
        line = raw.rstrip()
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c or "") for c in cells):
                continue
            if not in_table:
                out.append("<table><thead>")
                out.append("<tr>" + "".join(f"<th>{_inline_md(c)}</th>" for c in cells) + "</tr>")
                out.append("</thead><tbody>")
                in_table = True
                first = True
                continue
            tag = "td"
            out.append("<tr>" + "".join(f"<{tag}>{_inline_md(c)}</{tag}>" for c in cells) + "</tr>")
        else:
            if in_table:
                out.append("</tbody></table>")
                in_table = False
            if in_list and not raw.startswith(("- ", "  - ")):
                out.append("</ul>")
                in_list = False
            if not line.strip():
                continue
            if line.startswith("# "):
                out.append(f"<h1>{_inline_md(line[2:])}</h1>")
            elif line.startswith("## "):
                out.append(f"<h2>{_inline_md(line[3:])}</h2>")
            elif line.startswith("### "):
                out.append(f"<h3>{_inline_md(line[4:])}</h3>")
            elif line.startswith("> "):
                out.append(f"<blockquote>{_inline_md(line[2:])}</blockquote>")
            elif line.startswith("- "):
                if not in_list:
                    out.append("<ul>")
                    in_list = True
                out.append(f"<li>{_inline_md(line[2:])}</li>")
            elif line.startswith("  - "):
                if not in_list:
                    out.append("<ul>")
                    in_list = True
                out.append(f"<li style='margin-left:18px'>{_inline_md(line[4:])}</li>")
            elif line.startswith("---"):
                out.append("<hr>")
            else:
                out.append(f"<p>{_inline_md(line)}</p>")
    if in_table:
        out.append("</tbody></table>")
    if in_list:
        out.append("</ul>")
    body = "\n".join(out)
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>EasyBOM 多源工程一致性联合核对报告</title>"
        "<style>body{font:14px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei',sans-serif;"
        "max-width:1180px;margin:28px auto;padding:0 20px;color:#1f2937;background:#fff}"
        "h1{font-size:22px;border-bottom:2px solid #2563eb;padding-bottom:8px}"
        "h2{font-size:17px;margin-top:26px;color:#1e3a8a}h3{font-size:15px;margin-top:18px}"
        "table{border-collapse:collapse;width:100%;margin:10px 0;font-size:13px}"
        "th,td{border:1px solid #cbd5e1;padding:5px 8px;text-align:left;vertical-align:top}"
        "th{background:#f1f5f9}tr:nth-child(even) td{background:#f8fafc}"
        "code{background:#f1f5f9;border-radius:4px;padding:1px 4px;font-size:12px}"
        "blockquote{margin:12px 0;padding:8px 12px;background:#f8fafc;border-left:3px solid #94a3b8;color:#475569}"
        "ul{margin:6px 0}</style></head><body>\n" + body + "\n</body></html>\n"
    )


def _inline_md(text: str) -> str:
    s = _html.escape(str(text))
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    return s


def write_consistency_report(result: Dict[str, Any], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    suffix = p.suffix.lower()
    if suffix == ".json":
        p.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    elif suffix == ".html":
        p.write_text(consistency_html(result), encoding="utf-8")
    else:
        p.write_text(consistency_markdown(result), encoding="utf-8")
    return p
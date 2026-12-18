"""BOM 与贴片坐标文件（CPL / Pick-and-Place）一致性检查。

定位是**辅助核对生产文件**，不是完整 DFM 引擎：
- 只核对位号是否一致、应贴/不贴是否一致、坐标/角度/层别是否可解析、封装是否明显冲突；
- 手焊直插件、测试点、安装孔、DNP/选装件按原因跳过，并在结果里说明跳过了多少，
  不静默忽略；
- 不判断坐标是否在板框内、不判断角度方向是否正确（缺少板框和器件封装旋转基准）。
"""
from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .io import _read_csv_text
from .model import BomItem, _clean_text, split_designators
from .rules import AuditIssue, summarize_issues

# CPL 表头别名：嘉立创 EDA、Altium、KiCad、Pads 常见写法都尽量覆盖。
CPL_HEADER_ALIASES: Dict[str, List[str]] = {
    "designator": [
        "designator", "designators", "ref", "refs", "reference", "reference designator",
        "refdes", "位号", "位号标识", "器件位号",
    ],
    "x": [
        "mid x", "midx", "pos x", "posx", "center x", "centerx", "x", "x坐标",
        "坐标x", "x位置", "x(mm)", "x (mm)", "location x", "loc x",
    ],
    "y": [
        "mid y", "midy", "pos y", "posy", "center y", "centery", "y", "y坐标",
        "坐标y", "y位置", "y(mm)", "y (mm)", "location y", "loc y",
    ],
    "layer": ["layer", "side", "层", "层别", "板面", "贴片面", "top/bottom"],
    "rotation": [
        "rotation", "rot", "angle", "rotation(deg)", "rotation (deg)",
        "角度", "旋转角度", "旋转度数", "degree", "degrees",
    ],
    "package": [
        "package", "footprint", "package/footprint", "封装", "封装名", "pattern",
    ],
}

# 明确属于非贴片/非 SMT 的类别；连接器不在这里一刀切，因为很多 Type-C/HDR 是贴片件。
_NON_SMT_CATEGORIES = {"测试点", "安装孔", "定位孔", "结构件", "机械件", "包装", "线材"}

# 封装里明确写出手焊/通孔特征的情况。
_THROUGH_HOLE_HINTS = (
    "dip", "through hole", "through-hole", "thru hole", "thru-hole", "tht", "pth",
    "插件", "直插", "排针", "排母", "通孔",
)

_VALID_LAYERS = {
    "top", "t", "front", "顶层", "顶面", "正面", "top layer",
    "bottom", "b", "back", "底层", "底面", "背面", "bottom layer",
}

_NUM_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
# 生产坐标必须是「完整数值 + 可选单位」：允许整数、小数、前导点（.5）与尾点（12.），
# 不允许在字符串里搜索第一个数字——否则 .5 会被读成 5、-.5 丢负号、12.3.4 被截成 12.3。
_COORD_CELL_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*([A-Za-z]*)$")
# 常见 Unicode 负号/破折号统一成 ASCII 负号，避免 −12.5 被当成正数。
_MINUS_TRANSLATION = str.maketrans({
    "\u2212": "-",  # MINUS SIGN
    "\u2013": "-",  # EN DASH
    "\u2014": "-",  # EM DASH
    "\uff0d": "-",  # FULLWIDTH HYPHEN-MINUS
    "\ufe63": "-",  # SMALL HYPHEN-MINUS
})
_EXPONENT_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)[eE][+-]?\d+$")
_UNIT_ALIASES = {
    "mm": "mm",
    "mil": "mil",
    "in": "in",
    "inch": "in",
    "inches": "in",
}


def _normalize_unit(text: Any) -> str:
    """把单位写法归一为 mm / mil / in；无法识别返回空串。"""
    key = _clean_text(text).lower()
    return _UNIT_ALIASES.get(key, "")


@dataclass
class CplRow:
    """CPL 一行（一个位号）；同一格写多个位号时拆成多行。"""

    designator: str
    x: Optional[float] = None
    y: Optional[float] = None
    layer: str = ""
    rotation: Optional[float] = None
    rotation_raw: str = ""
    package: str = ""
    source_row: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)
    # 单元格内显式写出的单位（mm/mil/in），未写时为空串；列最终单位见 CplParseResult
    x_unit: str = ""
    y_unit: str = ""
    # 坐标单元格无法构成完整数值时的中文说明（含行号/位号/轴/原值）；由一致性检查按行报 Error
    coord_error: str = ""


@dataclass
class CplParseResult:
    rows: List[CplRow]
    has_layer: bool = False
    has_rotation: bool = False
    has_package: bool = False
    skipped_rows: int = 0
    source: str = ""
    # 从表头或坐标单元格确认的列单位（mm/mil/in）；无法确认时保持空串，不猜测转换。
    # 生产交付包要求单位明确（见 delivery._validate_cpl_export）。
    x_unit: str = ""
    y_unit: str = ""
    # v0.6.7 最终收尾（任务 E）：X/Y 两轴单位不一致时不静默换算，也不当作可直接生产的坐标文件。
    # 解析仍然成功（便于诊断与人工核对），但 axis_unit_conflict 为真时一致性检查报 Error、
    # 交付包校验拒绝（见 delivery._validate_cpl_export / check_delivery_package）。
    axis_unit_conflict: bool = False
    unit_message: str = ""


def _norm_header(text: Any) -> str:
    """表头归一：小写、去括号单位、去空格下划线连字符。"""
    s = _clean_text(text).lower()
    s = re.sub(r"[\(（].*?[\)）]", "", s)
    s = re.sub(r"[\s_\-./]+", "", s)
    return s


def map_cpl_headers(headers: Iterable[Any]) -> Dict[str, int]:
    """把表头行映射到字段 → 列下标；找不到位号或 X/Y 时返回部分映射，由调用方判断。"""
    normalized = [_norm_header(h) for h in headers]
    mapping: Dict[str, int] = {}
    for field_name, aliases in CPL_HEADER_ALIASES.items():
        alias_keys = [_norm_header(a) for a in aliases]
        # 先精确匹配，避免 X 误命中别的列
        for idx, key in enumerate(normalized):
            if key and key in alias_keys:
                mapping[field_name] = idx
                break
        if field_name in mapping:
            continue
        # 再按常见带单位写法做温和匹配
        for idx, key in enumerate(normalized):
            if not key:
                continue
            if field_name == "x" and key in {"midxmm", "posxmm", "centerxmm", "xmm"}:
                mapping[field_name] = idx
                break
            if field_name == "y" and key in {"midymm", "posymm", "centerymm", "ymm"}:
                mapping[field_name] = idx
                break
            if field_name == "rotation" and ("rotation" in key or "angle" in key):
                mapping[field_name] = idx
                break
    return mapping


def _parse_number(value: Any) -> Optional[float]:
    text = _clean_text(value).replace("，", ".")
    if not text:
        return None
    match = _NUM_RE.search(text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _row_values(row: Any) -> List[Any]:
    return list(row) if isinstance(row, (list, tuple)) else []


def _header_unit(header: Any) -> str:
    """从原始表头提取明确单位；未写或无法识别时返回空串，不做默认猜测。

    v0.6.7 复核修复：表头映射会把括号单位剥掉，因此这里必须识别贴片坐标常见的
    英制写法 ``in`` / ``inches``，否则导出时 ``(in)`` 丢失而回读又误判为通过。
    v0.6.7 真机修复：统一归一为 mm / mil / in，便于和单元格单位比较与回读。
    """
    text = _clean_text(header)
    if not text:
        return ""
    m = re.search(r"(?i)[\(\[（]\s*(mm|mil|inches|inch|in)\s*[\)\]）]", text)
    if not m:
        m = re.search(r"(?i)(?:^|[\s_])(mm|mil|inches|inch|in)\s*$", text)
    return _normalize_unit(m.group(1)) if m else ""


def _coord_error_prefix(row_number: int, axis: str, designator: str) -> str:
    """统一错误定位前缀：行号 + 位号（若已知）+ 坐标轴。"""
    prefix = f"坐标文件第 {row_number} 行"
    if designator:
        prefix += f"（位号 {designator}）"
    return f"{prefix} {axis} 坐标"


def _parse_coord_cell(value: Any, axis: str, row_number: int,
                     designator: str = "") -> Tuple[Optional[float], str, str]:
    """解析单个 X/Y 坐标单元格，返回 (数值, 单元格单位, 错误说明)。

    - 真实嘉立创 EDA 导出的 TSV/CSV 会把单位写在坐标里（如 ``60.706mm``、``2390mil``），
      表头只有 ``Mid X``；单位必须随数值一起提取，不能只拿数字后丢掉。
    - v0.6.7 最终收尾（任务 A）：生产坐标改为「完整字符串解析」。旧实现用正则在字符串里
      搜第一个数字，会把 ``.5`` 读成 5、``-.5`` 读成正 5、``−12.5`` 读成正 12.5、
      ``12.3.4`` 截成 12.3，属于静默产生错误生产坐标，必须改为整串匹配。
    - 无法构成完整数值时返回 (None, "", 错误说明)，由一致性检查按行报 Error（含行号/位号/轴/原值）；
      只有「看起来带单位但单位不认识」（如 60cm）才直接抛错，避免整列量纲被猜测。
    - 空单元格返回 (None, "", "")，仍由 invalid_coordinate 报告缺坐标。
    """
    raw = _clean_text(value)
    text = raw.translate(_MINUS_TRANSLATION)
    # 去掉全角空格，但不做任何"容错截断"
    text = text.replace("\u3000", " ").strip()
    if not text:
        return None, "", ""
    prefix = _coord_error_prefix(row_number, axis, designator)
    if "," in text or "，" in text:
        return None, "", (
            f"{prefix}「{raw}」含逗号；不支持把逗号当作小数点或千分位分隔符，"
            "请改用英文句点（例如 1.25）后重新导出。"
        )
    if _EXPONENT_RE.match(text):
        return None, "", (
            f"{prefix}「{raw}」是科学计数法；坐标必须写成普通十进制数字（例如 0.00125），"
            "请改用十进制小数重新导出。"
        )
    match = _COORD_CELL_RE.match(text)
    if not match:
        return None, "", (
            f"{prefix}「{raw}」不是合法的数值坐标；只接受完整的十进制数字"
            "（可带正负号、可带 mm/mil/in 单位），不接受字母、斜杠或多个小数点。"
        )
    number = float(match.group(1))
    if not math.isfinite(number):
        # NaN / Infinity / 溢出成 inf 的巨长数字都不是有效生产坐标
        return None, "", (
            f"{prefix}「{raw}」不是有限数值（NaN/Infinity 不能作为生产坐标），请检查原始导出。"
        )
    raw_unit = match.group(2)
    if not raw_unit:
        return number, "", ""
    unit = _normalize_unit(raw_unit)
    if not unit:
        # 单位写法无法识别（60cm / 10mmabc 等）：整列量纲不可确认，直接拒绝解析
        raise ValueError(
            f"{prefix}「{raw}」的单位「{raw_unit}」无法识别；"
            "仅支持 mm、mil、in（inch/inches 视作 in），请统一后重新导出。"
        )
    return number, unit, ""


def _resolve_axis_unit(axis: str, header_unit: str,
                       samples: List[Tuple[int, str]]) -> str:
    """合并表头单位与各单元格单位，冲突/混用时报可读错误，不猜测换算。

    samples 为 [(行号, 单元格单位)]，仅包含坐标值非空且带单位的单元格。
    """
    unit_samples = [(row_no, unit) for row_no, unit in samples if unit]
    if header_unit:
        conflict = next(((row_no, unit) for row_no, unit in unit_samples if unit != header_unit), None)
        if conflict:
            row_no, unit = conflict
            raise ValueError(
                f"坐标文件第 {row_no} 行 {axis} 坐标单位「{unit}」与表头声明的「{header_unit}」冲突；"
                "拒绝自动猜测或换算，请统一单位后重新导出。"
            )
        return header_unit
    distinct = sorted({unit for _, unit in unit_samples})
    if len(distinct) > 1:
        rows_by_unit = []
        for unit in distinct:
            first_row = next(row_no for row_no, u in unit_samples if u == unit)
            rows_by_unit.append(f"{unit}（如第 {first_row} 行）")
        raise ValueError(
            f"坐标文件 {axis} 坐标列混用单位：{'、'.join(rows_by_unit)}；"
            "拒绝静默按某一种单位处理，请统一单位后重新导出。"
        )
    if len(distinct) == 1:
        inferred = distinct[0]
        # 表头没写单位时，只要列里出现带单位单元格，其余有坐标的单元格也必须带单位；
        # 否则无法确认那一格究竟是 mm 还是 mil，不能静默继承。
        missing = next((row_no for row_no, unit in samples if not unit), None)
        if missing is not None:
            raise ValueError(
                f"坐标文件 {axis} 坐标列表头未声明单位，单元格单位不完整（第 {missing} 行缺少单位，"
                f"其他行为「{inferred}」）；请统一补齐单位后重新导出。"
            )
        return inferred
    return ""


def _find_header(rows: List[List[Any]]) -> Tuple[Optional[int], Dict[str, int]]:
    """在前 12 行内找同时具备位号与 X/Y 的表头；EDA 导出有时前几行是标题。"""
    for idx, row in enumerate(rows[:12]):
        mapping = map_cpl_headers(row)
        if "designator" in mapping and "x" in mapping and "y" in mapping:
            return idx, mapping
    return None, {}


def _rows_from_csv_text(text: str) -> List[List[Any]]:
    lines = text.splitlines()
    sample = next((line for line in lines if line.strip()), "")
    delimiter = "\t" if "\t" in sample else ","
    return list(csv.reader(StringIO(text), delimiter=delimiter))


def _read_cpl_rows(path: Path, source_name: str = "") -> Tuple[List[List[Any]], str]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            # 优先找有表头的 sheet；都找不到时用第一个非空 sheet
            fallback: List[List[Any]] = []
            for ws in wb.worksheets:
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                if not fallback and any(any(_clean_text(v) for v in r) for r in rows):
                    fallback = rows
                header_idx, _ = _find_header(rows)
                if header_idx is not None:
                    return rows, source_name or path.name
            return fallback, source_name or path.name
        finally:
            wb.close()
    if suffix in {".xls"}:
        try:
            import xlrd  # type: ignore

            wb = xlrd.open_workbook(str(path))
            for sheet in wb.sheets():
                rows = [sheet.row_values(i) for i in range(sheet.nrows)]
                header_idx, _ = _find_header(rows)
                if header_idx is not None:
                    return rows, source_name or path.name
            if wb.nsheets:
                sheet = wb.sheet_by_index(0)
                return [sheet.row_values(i) for i in range(sheet.nrows)], source_name or path.name
        except ImportError as exc:
            raise ValueError("读取 .xls 需要安装 xlrd；请另存为 .xlsx 或 .csv") from exc
    text = _read_csv_text(path)
    return _rows_from_csv_text(text), source_name or path.name


def parse_cpl(path: Path, source_name: str = "") -> CplParseResult:
    """读取 CPL 文件，返回解析后的行与解析摘要。

    找不到位号/X/Y 表头时抛出 ``ValueError``，由 CLI/服务层转成可读提示。
    """
    raw_rows, name = _read_cpl_rows(path, source_name)
    header_idx, mapping = _find_header(raw_rows)
    if header_idx is None or "designator" not in mapping or "x" not in mapping or "y" not in mapping:
        raise ValueError(
            "没有识别到坐标文件表头：至少需要位号（Designator/位号）以及 X、Y 坐标列。"
        )

    def cell(row: List[Any], field_name: str) -> Any:
        idx = mapping.get(field_name)
        return row[idx] if idx is not None and idx < len(row) else ""

    header_row = raw_rows[header_idx]
    x_col = mapping.get("x")
    y_col = mapping.get("y")
    header_x_unit = _header_unit(header_row[x_col]) if x_col is not None and x_col < len(header_row) else ""
    header_y_unit = _header_unit(header_row[y_col]) if y_col is not None and y_col < len(header_row) else ""

    rows: List[CplRow] = []
    skipped = 0
    x_unit_samples: List[Tuple[int, str]] = []
    y_unit_samples: List[Tuple[int, str]] = []
    for offset, raw_row in enumerate(raw_rows[header_idx + 1:], start=header_idx + 2):
        if not any(_clean_text(v) for v in raw_row):
            continue
        refs = split_designators(cell(raw_row, "designator"))
        if not refs:
            skipped += 1
            continue
        # 位号用于错误定位：多器件共用一行时按首个位号提示
        ref_label = refs[0] if len(refs) == 1 else "/".join(refs)
        x, cell_x_unit, x_error = _parse_coord_cell(cell(raw_row, "x"), "X", offset, ref_label)
        y, cell_y_unit, y_error = _parse_coord_cell(cell(raw_row, "y"), "Y", offset, ref_label)
        coord_error = "；".join(msg for msg in (x_error, y_error) if msg)
        if x is not None:
            x_unit_samples.append((offset, cell_x_unit))
        if y is not None:
            y_unit_samples.append((offset, cell_y_unit))
        layer = _clean_text(cell(raw_row, "layer"))
        rotation_raw = _clean_text(cell(raw_row, "rotation"))
        rotation = _parse_number(rotation_raw)
        package = _clean_text(cell(raw_row, "package"))
        raw = {
            _clean_text(h): (raw_row[i] if i < len(raw_row) else "")
            for i, h in enumerate(raw_rows[header_idx])
        }
        for ref in refs:
            rows.append(CplRow(
                designator=ref,
                x=x, y=y, layer=layer,
                rotation=rotation, rotation_raw=rotation_raw,
                package=package, source_row=offset, raw=dict(raw),
                x_unit=cell_x_unit, y_unit=cell_y_unit,
                coord_error=coord_error,
            ))
    x_unit = _resolve_axis_unit("X", header_x_unit, x_unit_samples)
    y_unit = _resolve_axis_unit("Y", header_y_unit, y_unit_samples)
    # 任务 E：两轴单位各自都明确、但彼此不同（如 X 轴 mm、Y 轴 mil）时，
    # 说明这份导出混用了量纲。这里不做任何换算，只标记冲突并给出可读说明，
    # 由一致性检查与交付校验决定阻断（诊断可以看，生产不能直接交付）。
    axis_unit_conflict = bool(x_unit and y_unit and x_unit != y_unit)
    unit_message = ""
    if axis_unit_conflict:
        unit_message = (
            f"坐标文件 X 轴单位为 {x_unit}、Y 轴单位为 {y_unit}，两轴单位不一致；"
            "EasyBOM 不做静默换算，这份坐标不能直接作为生产 CPL，请统一单位后重新导出。"
        )
    return CplParseResult(
        rows=rows,
        has_layer="layer" in mapping,
        has_rotation="rotation" in mapping,
        has_package="package" in mapping,
        skipped_rows=skipped,
        source=name,
        x_unit=x_unit,
        y_unit=y_unit,
        axis_unit_conflict=axis_unit_conflict,
        unit_message=unit_message,
    )


def _leading_prefix(designator: str) -> str:
    match = re.match(r"^([A-Za-z]+)", designator or "")
    return match.group(1).upper() if match else ""


def classify_bom_item(item: BomItem) -> str:
    """判断 BOM 行对 SMT 坐标核对的角色。

    返回：``smt``（默认参与核对）、``zero_qty``、``dnp``、``optional``、
    ``test_or_mechanical``、``through_hole``。只有 ``smt`` 会要求必须在 CPL 中出现。
    """
    if item.quantity is not None and item.quantity == 0:
        return "zero_qty"
    if item.assembly_status == "dnp":
        return "dnp"
    if item.assembly_status == "optional":
        return "optional"
    cat = (item.category or "").strip()
    if cat in _NON_SMT_CATEGORIES:
        return "test_or_mechanical"
    if _leading_prefix((item.designators or [""])[0]) in {"TP", "MH", "MT"}:
        return "test_or_mechanical"
    fp = (item.footprint or "").lower()
    if any(hint in fp for hint in _THROUGH_HOLE_HINTS):
        return "through_hole"
    return "smt"


def _is_layer_valid(text: str) -> bool:
    return _clean_text(text).lower() in _VALID_LAYERS


def _package_norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "", (text or "").upper())


def _package_core(text: str) -> str:
    norm = _package_norm(text)
    # EDA 常用 C0402/R0603 命名，和商城 0402/0603 指同一尺寸
    if re.fullmatch(r"[RCL]\d{4}", norm):
        return norm[1:]
    return norm


def _packages_compatible(a: str, b: str) -> bool:
    """保守比较封装：相同或一方包含另一方算兼容，否则才报疑似不一致。"""
    ca, cb = _package_core(a), _package_core(b)
    if not ca or not cb:
        return True
    if ca == cb or ca.endswith(cb) or cb.endswith(ca):
        return True
    # 至少一边必须像明确的封装尺寸/型号（含数字且长度>=3），避免把空泛词误报
    return not (len(ca) >= 3 and len(cb) >= 3 and any(ch.isdigit() for ch in ca) and any(ch.isdigit() for ch in cb))


def _issue(level: str, rule: str, designators: List[str], message: str,
           suggestion: str, row_number: int = 0) -> AuditIssue:
    return AuditIssue(
        level=level,
        rule=rule,
        designators=designators,
        message=message,
        suggestion=suggestion,
        row_number=row_number,
    )


def check_bom_cpl(items: List[BomItem], cpl: CplParseResult) -> Dict[str, Any]:
    """核对 BOM 与 CPL，返回结构化结果（含 issues/summary/skippedReasons）。"""
    issues: List[AuditIssue] = []
    bom_by_ref: Dict[str, List[BomItem]] = {}
    roles: Dict[str, str] = {}
    skipped_reasons: Dict[str, int] = {
        "dnp": 0, "optional": 0, "throughHole": 0, "testOrMechanical": 0, "zeroQty": 0,
    }
    role_key = {
        "dnp": "dnp", "optional": "optional", "through_hole": "throughHole",
        "test_or_mechanical": "testOrMechanical", "zero_qty": "zeroQty",
    }
    expected_smt: List[str] = []
    for item in items:
        role = classify_bom_item(item)
        for ref in item.designators:
            bom_by_ref.setdefault(ref, []).append(item)
            roles[ref] = role
            if role == "smt":
                if ref not in expected_smt:
                    expected_smt.append(ref)
            if role in role_key:
                skipped_reasons[role_key[role]] += 1

    # 1) CPL 重复位号
    cpl_by_ref: Dict[str, List[CplRow]] = {}
    for row in cpl.rows:
        cpl_by_ref.setdefault(row.designator, []).append(row)
    for ref, rows in cpl_by_ref.items():
        if len(rows) > 1:
            rows_text = "、".join(str(r.source_row) for r in rows[:5])
            issues.append(_issue(
                "Error", "duplicate_cpl_ref", [ref],
                f"坐标文件中位号 {ref} 出现 {len(rows)} 次（行 {rows_text}），贴片机会重复贴装。",
                "在 EDA 中检查是否多板合并导出或同一器件被重复放入坐标文件，按单板重新导出。",
                rows[0].source_row,
            ))

    # 2) BOM 应贴位号缺失 / 不贴或选装位号出现在 CPL / CPL 多余位号
    for ref in expected_smt:
        if ref not in cpl_by_ref:
            issues.append(_issue(
                "Error", "bom_missing_in_cpl", [ref],
                f"BOM 中应贴器件 {ref} 未出现在坐标文件里，可能贴片漏贴或坐标文件漏导出。",
                "核对原理图中该位号是否应贴；从 EDA 重新导出坐标文件，确认该位号在 CPL 中。",
            ))
    for ref, rows in cpl_by_ref.items():
        if ref not in bom_by_ref:
            issues.append(_issue(
                "Warning", "cpl_missing_in_bom", [ref],
                f"坐标文件位号 {ref} 不在 BOM 中，可能多贴、位号不一致，或 BOM 与 PCB 版本不同步。",
                "确认 BOM 与 PCB 是否为同一版本；若为测试点/工艺点请从坐标文件移除或在 BOM 标注。",
                rows[0].source_row,
            ))
            continue
        role = roles.get(ref)
        if role == "dnp":
            issues.append(_issue(
                "Warning", "dnp_in_cpl", [ref],
                f"BOM 标注 {ref} 为 DNP/不贴，但坐标文件仍包含它，贴片机可能误贴。",
                "确认当前装配版本：若确为不贴，在导出坐标文件时排除该位号，或通知贴片厂删除。",
                rows[0].source_row,
            ))
        elif role == "optional":
            issues.append(_issue(
                "Warning", "variant_mismatch", [ref],
                f"BOM 标注 {ref} 为选装/变体器件，但本次坐标文件包含它，需确认当前变体是否应贴。",
                "确认本次打样对应哪个配置变体；若该位号不属于本变体，从坐标文件排除。",
                rows[0].source_row,
            ))
        elif role == "through_hole":
            # 手焊/直插件出现在 CPL：通常是用户手工焊，也可能是误导出；提示而不强判错误
            issues.append(_issue(
                "Info", "through_hole_in_cpl", [ref],
                f"BOM 判断 {ref} 为插件/手焊封装，但坐标文件包含该位号；若需贴片厂代焊请确认工艺。",
                "确认该位号是否由 SMT 贴片机贴装；手焊件可从 CPL 移除，避免贴片厂报错。",
                rows[0].source_row,
            ))
        elif role == "test_or_mechanical":
            issues.append(_issue(
                "Info", "mechanical_in_cpl", [ref],
                f"BOM 判断 {ref} 为测试点/结构件，但坐标文件包含该位号；确认是否被误当作贴片件。",
                "测试点/安装孔通常不需要 SMT 贴装，确认后从 CPL 移除。",
                rows[0].source_row,
            ))

    # 3) 坐标、角度、层别字段可解析性
    # 任务 E：X/Y 两轴单位不一致时，坐标数值本身不能直接用于贴片（mm/mil 混用会错位），
    # 这里报 Error 明确阻断，且不提供任何自动换算。
    if getattr(cpl, "axis_unit_conflict", False):
        issues.append(_issue(
            "Error", "cpl_axis_unit_mismatch", [],
            getattr(cpl, "unit_message", "") or "坐标文件 X/Y 两轴单位不一致，不能直接作为生产坐标。",
            "在 EDA 导出时把 X、Y 统一为同一单位（mm 或 mil）后重新导出坐标文件。",
        ))
    for row in cpl.rows:
        if row.x is None or row.y is None:
            detail = getattr(row, "coord_error", "") or ""
            issues.append(_issue(
                "Error", "invalid_coordinate", [row.designator],
                detail or f"坐标文件位号 {row.designator} 的 X/Y 坐标缺失或无法解析（行 {row.source_row}）。",
                "按原始导出核对这一行的 X/Y 数值与单位；修正或从 EDA 重新导出坐标文件。",
                row.source_row,
            ))
        if cpl.has_rotation and row.rotation_raw and row.rotation is None:
            issues.append(_issue(
                "Warning", "invalid_rotation", [row.designator],
                f"坐标文件位号 {row.designator} 的角度「{row.rotation_raw}」无法解析为数字（行 {row.source_row}）。",
                "确认旋转角度列格式（通常为 0–360 度）；修正后重新导出。",
                row.source_row,
            ))
        if cpl.has_layer and not _is_layer_valid(row.layer):
            issues.append(_issue(
                "Warning", "invalid_layer", [row.designator],
                f"坐标文件位号 {row.designator} 的层别「{row.layer or '（空）'}」无法识别（行 {row.source_row}）。",
                "层别应为 Top/Bottom（或 T/B、顶层/底层）；修正后重新导出。",
                row.source_row,
            ))

    # 4) 封装明显冲突（两边都有记录时才比）
    if cpl.has_package:
        for row in cpl.rows:
            if not row.package:
                continue
            for item in bom_by_ref.get(row.designator, []):
                if item.footprint and roles.get(row.designator) == "smt":
                    if not _packages_compatible(row.package, item.footprint):
                        issues.append(_issue(
                            "Warning", "cpl_package_mismatch", [row.designator],
                            f"位号 {row.designator} 在 BOM 封装为「{item.footprint}」，坐标文件封装为「{row.package}」，可能器件贴错封装。",
                            "核对 BOM 与 PCB 封装是否一致；若只是命名差异（如 C0402 vs 0402）可忽略，否则重新同步。",
                            row.source_row,
                        ))

    # 5) 应贴数量 vs CPL 位号数量（忽略重复后的唯一数量）
    cpl_unique = len(cpl_by_ref)
    if len(expected_smt) != cpl_unique:
        issues.append(_issue(
            "Warning", "assembly_qty_mismatch", [],
            f"BOM 中应贴位号 {len(expected_smt)} 个，坐标文件唯一 CPL 位号 {cpl_unique} 个，数量不一致。",
            "结合上方缺失/多余明细逐项核对；若 CPL 含手焊件，请从 CPL 中移除后再比对。",
        ))

    summary = summarize_issues(issues)
    return {
        "ok": summary.get("Error", 0) == 0,
        "counts": summary,
        "smtExpected": len(expected_smt),
        "cplRows": len(cpl.rows),
        "cplUnique": cpl_unique,
        "matched": sum(1 for ref in expected_smt if ref in cpl_by_ref),
        "skippedReasons": skipped_reasons,
        "skippedRows": cpl.skipped_rows,
        "hasLayer": cpl.has_layer,
        "hasRotation": cpl.has_rotation,
        "hasPackage": cpl.has_package,
        "issues": issues,
    }


def cpl_result_to_dict(result: Dict[str, Any], bom_name: str, cpl_name: str) -> Dict[str, Any]:
    """转成 JSON 友好的字典（CLI --json / 服务端复用）。"""
    issues = result.get("issues") or []
    return {
        "bom": bom_name,
        "cpl": cpl_name,
        "ok": bool(result.get("ok")),
        "counts": result.get("counts") or {},
        "smtExpected": result.get("smtExpected", 0),
        "cplRows": result.get("cplRows", 0),
        "cplUnique": result.get("cplUnique", 0),
        "matched": result.get("matched", 0),
        "skippedReasons": result.get("skippedReasons") or {},
        "skippedRows": result.get("skippedRows", 0),
        "hasLayer": bool(result.get("hasLayer")),
        "hasRotation": bool(result.get("hasRotation")),
        "hasPackage": bool(result.get("hasPackage")),
        "issues": [
            {
                "level": i.level, "rule": i.rule, "designators": i.designators,
                "message": i.message, "suggestion": i.suggestion, "row": i.row_number,
            }
            for i in issues
        ],
    }


def cpl_markdown(result: Dict[str, Any], bom_name: str, cpl_name: str) -> str:
    """生成可读的 Markdown 报告。"""
    counts = result.get("counts") or {}
    reasons = result.get("skippedReasons") or {}
    lines = [
        "# BOM ↔ 贴片坐标一致性检查",
        "",
        f"- BOM：`{bom_name}`",
        f"- 坐标文件：`{cpl_name}`",
        f"- 应贴 SMT 位号：{result.get('smtExpected', 0)} 个；CPL 唯一 位号：{result.get('cplUnique', 0)} 个；"
        f"匹配 {result.get('matched', 0)} 个",
        f"- 结果：Error {counts.get('Error', 0)}，Warning {counts.get('Warning', 0)}，Info {counts.get('Info', 0)}",
        f"- 跳过说明：DNP {reasons.get('dnp', 0)}、选装 {reasons.get('optional', 0)}、"
        f"手焊/直插 {reasons.get('throughHole', 0)}、测试点/结构件 {reasons.get('testOrMechanical', 0)}、"
        f"数量为 0 {reasons.get('zeroQty', 0)}",
    ]
    if result.get("skippedRows"):
        lines.append(f"- 坐标文件空位号跳过的行：{result['skippedRows']}")
    if not result.get("hasLayer"):
        lines.append("- 提示：坐标文件未包含层别列，未检查层别。")
    if not result.get("hasRotation"):
        lines.append("- 提示：坐标文件未包含角度列，未检查旋转角度。")
    lines.extend(["", "## 问题明细", ""])
    issues = result.get("issues") or []
    if not issues:
        lines.append("未发现位号/坐标一致性异常。")
    else:
        lines.append("| 级别 | 规则 | 位号 | 发现 | 建议 |")
        lines.append("|---|---|---|---|---|")
        for issue in issues:
            refs = ", ".join(issue.designators) if issue.designators else "—"
            msg = issue.message.replace("|", "\\|")
            sug = issue.suggestion.replace("|", "\\|")
            lines.append(f"| {issue.level} | `{issue.rule}` | {refs} | {msg} | {sug} |")
    lines.extend([
        "",
        "> 说明：本检查只核对 BOM 与坐标文件的位号/应贴状态/坐标字段可解析性，"
        "不判断坐标是否在板框内或角度方向是否正确；手焊件、测试点等已按原因跳过并计数。",
    ])
    return "\n".join(lines)


def check_bom_cpl_files(bom_path: Path, cpl_path: Path) -> Dict[str, Any]:
    """便捷入口：读取两个文件并返回 JSON 友好字典。"""
    from .io import load_bom

    items = load_bom(Path(bom_path))
    cpl = parse_cpl(Path(cpl_path))
    result = check_bom_cpl(items, cpl)
    return cpl_result_to_dict(result, Path(bom_path).name, cpl.source or Path(cpl_path).name)


def write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
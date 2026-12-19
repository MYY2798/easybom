"""BOM 与贴片坐标文件（CPL / Pick-and-Place）一致性检查。

定位是**辅助核对生产文件**，不是完整 DFM 引擎：
- 只核对位号是否一致、应贴/不贴是否一致、坐标/角度/层别是否可解析、封装是否明显冲突；
- v0.6.7 补强：提供 ``compare_cpl_to_pcb`` 把 CPL 坐标与工程快照 PCB 坐标换算到 mm 后比对
  （默认容差 0.05 mm），用于发现“工程里移动了器件但 CPL 还是旧的”；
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
    # v0.6.7 补强（任务 01）：部分导出会在坐标文件带板卡列；有该列时按（板卡, 位号）匹配，
    # 没有该列且工程为多板同名位号时不做静默覆盖，而是报歧义并置 UNVERIFIED。
    "board": ["board", "board name", "boardname", "board id", "板卡", "板名", "板卡名"],
}

# 明确属于非贴片/非 SMT 的类别；连接器不在这里一刀切，因为很多 Type-C/HDR 是贴片件。
_NON_SMT_CATEGORIES = {"测试点", "安装孔", "定位孔", "结构件", "机械件", "包装", "线材"}

# v0.6.7 第六轮：封装/供应商封装里明确写出手焊/通孔特征的情况。
# 除英文通孔缩写外，补上真实工程实测到的 TO-92、HC-49 晶振、轴向引线电阻、
# 立创 EDA 的 xxx-TH_xxx 命名（如 CAP-TH_、MODULE-TH_、DC-IN-TH_、LED-TH_）。
# 只按封装特征判定，不按 R/C/U 等位号前缀猜测装配方式。
_THROUGH_HOLE_HINTS = (
    "dip", "through hole", "through-hole", "thru hole", "thru-hole", "tht", "pth",
    "to-92", "to-220", "to-247", "to-126", "to-3p", "hc-49", "res_1/4w", "res_1/2w",
    "axial", "轴向导", "径向引线", "radial",
    "-th_", "_th_", "-th-", "-th ", "插件", "直插", "排针", "排母", "通孔",
)
# 明确的贴片封装特征；用于区分“没有通孔特征”与“确实无法确认”。
_SMD_FOOTPRINT_HINTS = (
    "0402", "0603", "0805", "1206", "1210", "2512", "sod-", "sot-", "soic", "sop-",
    "ssop", "tssop", "qfp", "qfn", "dfn", "bga", "lqfp", "msop", "smd", "贴片", "表面贴",
)
# 明确写“装配方式/贴装方式”的原始列关键字（用户显式装配策略优先于封装推断）。
_ASSEMBLY_POLICY_KEYS = (
    "assembly method", "assembly type", "mount type", "mounting", "贴装方式", "装配方式",
    "贴装类型", "装配类型", "焊接方式", "mount",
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

# v0.6.7 补强：坐标换算到毫米的系数（与 _UNIT_ALIASES 归一后的单位配套）。
# 嘉立创 EDA 专业版 PCB 内部坐标实测为 mil（2390 mil ≈ 60.706 mm），CPL 可能是 mm 或 mil，
# 必须统一换算到 mm 后再比较，不能直接拿原始数字相减。
UNIT_TO_MM: Dict[str, float] = {"mm": 1.0, "mil": 0.0254, "in": 25.4}

# CPL 坐标 ↔ 工程快照 PCB 坐标的允许偏差（毫米），来源可追溯、不拍脑袋放宽：
# - F1 真实嘉立创 EDA 专业版 V4.1.128 导出实测（base/mod 快照 vs mm/mil 两版 CPL，26 位号）：
#   最大偏差 0.018 mm（C1/C2，快照内部整数 mil 与 CPL 导出量化/舍入差异），其余位号 ≤ 0.0012 mm；
# - 真实器件移动 R1 79 mil = 2.007 mm，远大于该容差；
# - 因此取 0.05 mm（≈1.97 mil，约 2.8 倍实测最大偏差），既能吸收导出量化误差，又能稳定检出真实移位。
COORD_TOLERANCE_MM = 0.05
COORD_TOLERANCE_SOURCE = (
    "F1 真实 EDA 导出实测 26 位号快照↔CPL 最大偏差 0.018 mm（快照/CPL 导出量化与舍入）；"
    "取约 2.8 倍余量 0.05 mm（≈1.97 mil），远小于真实器件移位（R1 79 mil = 2.007 mm）"
)
# 旋转角度容差（度）：先对 360 取模（0° 与 360° 等价、-90° 与 270° 等价），再吸收浮点误差
# （快照实测 -90.00000000000001 与 CPL 270° 差 1e-14 度）。
ROTATION_TOLERANCE_DEG = 0.01

COORDINATE_MISMATCH_SUGGESTION = (
    "在 EDA 中确认该位号的当前 PCB 位置/旋转/层别后重新导出坐标文件（CPL），"
    "再重新执行多源一致性检查、预检与打包。"
)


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
    # 可选的板卡列（多板工程按板卡身份 + 位号匹配，避免同名位号静默覆盖）
    board: str = ""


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
    # v0.6.7 补强（任务 01）：从表头识别出的坐标基准语义（坐标系/原点/旋转/层别约定），
    # 只有与工程快照声明的 coordinate 基准兼容时才允许换算到 mm 做 PASSED/FAILED 判定。
    basis: Dict[str, Any] = field(default_factory=dict)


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
    # v0.6.7 补强（任务 01）：从表头识别坐标基准语义，只有与快照声明兼容时才允许判定 PASSED/FAILED
    def _hdr(field_name: str) -> str:
        idx = mapping.get(field_name)
        return _clean_text(header_row[idx]) if idx is not None and idx < len(header_row) else ""
    _x_hdr, _y_hdr = _hdr("x"), _hdr("y")
    _norm_hdr_key = lambda s: re.sub(r"[\s_\-./()（）]+", "", s.lower())
    _xk, _yk = _norm_hdr_key(_x_hdr), _norm_hdr_key(_y_hdr)
    _center = any(t in _xk or t in _yk for t in ("mid", "pos", "center", "中心"))
    _rot_hdr = _hdr("rotation")
    _rot_low = _rot_hdr.lower()
    _has_rot = "rotation" in mapping
    _rot_unit = "deg" if _has_rot and any(t in _rot_low for t in ("deg", "rotation", "angle", "角度", "旋转")) else ""
    cpl_basis = {
        "system": "cartesian-2d" if _center else "",
        "frame": "board-absolute" if _center else "",
        "origin": "board-origin" if _center else "",
        "yAxis": "up" if _center else "",
        "rotationUnit": _rot_unit,
        "rotationDirection": "ccw" if _rot_unit else "",
        "rotationConvention": "mod360" if _has_rot else "",
        "layerConvention": "top-bottom" if "layer" in mapping else "",
        "xHeader": _x_hdr,
        "yHeader": _y_hdr,
        "rotationHeader": _rot_hdr,
        "layerHeader": _hdr("layer"),
    }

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
        board_name = _clean_text(cell(raw_row, "board"))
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
                board=board_name,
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
        basis=cpl_basis,
    )


def _num_or_none(value: Any) -> Optional[float]:
    """把快照里的坐标/角度值转成有限 float；非数字/NaN/Inf 返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        text = _clean_text(value)
        if not text:
            return None
        try:
            num = float(text)
        except ValueError:
            return None
    return num if math.isfinite(num) else None


_SIDE_ALIASES = {
    "top": "Top", "t": "Top", "front": "Top", "顶层": "Top", "顶面": "Top", "正面": "Top",
    "top layer": "Top", "1": "Top",
    "bottom": "Bottom", "b": "Bottom", "back": "Bottom", "底层": "Bottom", "底面": "Bottom",
    "背面": "Bottom", "bottom layer": "Bottom", "2": "Bottom",
}


def _normalize_side(value: Any) -> str:
    """贴装面归一：Top/Bottom；无法识别返回空串。"""
    return _SIDE_ALIASES.get(_clean_text(value).lower(), "")


def _angle_diff_deg(a: float, b: float) -> float:
    """按 mod 360 约定求两角最小差：0° 与 360°、-90° 与 270° 判等价。"""
    diff = abs((a % 360.0) - (b % 360.0))
    return min(diff, 360.0 - diff)


# 快照侧与 CPL 侧必须同时明确声明且彼此一致的坐标基准语义字段（任务 01 要求 2/4/9/10）。
_SNAPSHOT_BASIS_REQUIRED = (
    "system", "frame", "origin", "yAxis",
    "rotationUnit", "rotationDirection", "rotationConvention", "layerConvention",
)
_CPL_BASIS_REQUIRED = (
    "system", "frame", "origin", "yAxis",
    "rotationUnit", "rotationDirection", "rotationConvention", "layerConvention",
)


def _new_snapshot_validation(tolerance_mm: float, rotation_tol: float) -> Dict[str, Any]:
    """初始化 cplSnapshotValidation 结果骨架（字段与评审要求对齐）。"""
    return {
        "status": "NOT_APPLICABLE",
        "checked": False,
        "matched": 0,
        "mismatched": 0,
        "unverifiedCount": 0,
        "issues": [],
        "unit": {"snapshot": [], "cpl": {"x": "", "y": ""}},
        "tolerance": {
            "positionMm": float(tolerance_mm),
            "rotationDeg": float(rotation_tol),
            "source": COORD_TOLERANCE_SOURCE,
        },
        "reason": "",
        "compared": 0,
        "comparedDesignators": [],
        "matchedDesignators": [],
        "mismatchedDesignators": [],
        "ambiguousDesignators": [],
        "uncomparedBoards": [],
        "onlyInSnapshot": [],
        "onlyInCpl": [],
        "ignoredDesignators": [],
        "coordinateBasis": {"snapshot": {}, "cpl": {}},
    }


def _fail_validation(result: Dict[str, Any], status: str, reason: str,
                     issue: Optional[Dict[str, Any]] = None, code: str = "unverified") -> Dict[str, Any]:
    """设置终态；issues 保留原因，方便接口/交付包直接展示未通过原因。"""
    result["status"] = status
    result["checked"] = status in {"PASSED", "FAILED"}
    result["reason"] = reason
    if issue is not None:
        result["issues"].append(issue)
    return result


def compare_cpl_to_pcb(
    boards: Any,
    cpl: Optional[CplParseResult],
    *,
    tolerance_mm: float = COORD_TOLERANCE_MM,
    rotation_tolerance_deg: float = ROTATION_TOLERANCE_DEG,
    excluded_designators: Any = None,
) -> Dict[str, Any]:
    """CPL 坐标 ↔ 工程快照 PCB 坐标的独立校验（返回 cplSnapshotValidation）。

    背景（F2 真机验收缺口）：在 EDA 里移动 PCB 器件（R1 79 mil = 2.007 mm）后，旧 CPL
    的位号/层别/角度都没变，``check_bom_cpl`` 与导出回读全部通过，贴片厂却会贴错位置。
    这里以工程快照的 PCB 坐标为独立基准，统一换算到 mm 后检查 X/Y、旋转、层别。

    规则（对应第四轮评审任务 01）：
    - 只有快照明确声明坐标单位 + 坐标基准（坐标系/原点/y 轴/旋转约定/层别约定），且 CPL
      表头能确认同一套基准时才判定 PASSED/FAILED；否则明确 UNVERIFIED，不冒充通过；
    - 单位只接受快照/CPL 明确声明的 mm/mil/in，绝不按坐标数值大小猜单位；
    - 按（板卡身份, 位号）匹配；多板同名位号未提供板卡列时不做静默覆盖，记 FAILED 并报歧义；
    - 位置容差按真实导出精度推导（见 COORD_TOLERANCE_SOURCE），旋转按 mod 360 比较；
    - CPL 缺坐标/坐标非法、快照缺旋转/层别等不会被静默忽略，而是记入 issues。
    """
    tol = float(tolerance_mm)
    rot_tol = float(rotation_tolerance_deg)
    result = _new_snapshot_validation(tol, rot_tol)
    # 任务 02：BOM 明确排除的 DNP/选装/手焊/测试点结构件/0 数量位号不参与生产坐标核对，
    # 既不因缺坐标误阻断合法任务，也不把它们算进 matched/mismatched。
    excluded = {_clean_text(x).upper() for x in (excluded_designators or []) if _clean_text(x)}
    result["ignoredDesignators"] = sorted(excluded)
    if cpl is None or not getattr(cpl, "rows", None):
        return _fail_validation(result, "NOT_APPLICABLE", "未提供 CPL 坐标文件，无需做快照坐标一致性校验")
    cpl_x_unit = _normalize_unit(getattr(cpl, "x_unit", ""))
    cpl_y_unit = _normalize_unit(getattr(cpl, "y_unit", ""))
    result["unit"]["cpl"] = {"x": cpl_x_unit, "y": cpl_y_unit}
    cpl_basis_raw = getattr(cpl, "basis", None)
    cpl_basis = {
        key: _clean_text((cpl_basis_raw or {}).get(key)).lower() if isinstance(cpl_basis_raw, dict) else ""
        for key in _CPL_BASIS_REQUIRED
    }
    # 归一 cpl 基准取值（与快照侧 canonical 保持一致）
    _cpl_basis_alias = {
        "rotationUnit": {"degree": "deg", "degrees": "deg"},
        "rotationDirection": {"counterclockwise": "ccw", "counter-clockwise": "ccw"},
        "rotationConvention": {"mod-360": "mod360"},
        "layerConvention": {"top/bottom": "top-bottom"},
    }
    for key, aliases in _cpl_basis_alias.items():
        if cpl_basis.get(key) in aliases:
            cpl_basis[key] = aliases[cpl_basis[key]]
    result["coordinateBasis"]["cpl"] = dict(cpl_basis)
    if not boards:
        return _fail_validation(
            result, "NOT_APPLICABLE",
            "未提供工程快照 PCB 数据，无法执行 CPL 坐标 ↔ 快照坐标校验",
        )
    if not isinstance(boards, (list, tuple)):
        return _fail_validation(result, "UNVERIFIED", "工程快照 boards 结构非法，无法执行坐标一致性校验")

    # ---- 1) 收集快照侧板卡、坐标基准与元件 ----
    usable_boards: List[Dict[str, Any]] = []
    board_basis_missing: List[str] = []
    comp_count = 0
    snap_units: set = set()
    for idx, board in enumerate(boards):
        if not isinstance(board, dict):
            continue
        pcb = board.get("pcb") if isinstance(board.get("pcb"), dict) else {}
        comps = [c for c in (pcb.get("components") or []) if isinstance(c, dict)]
        if not comps:
            continue
        comp_count += len(comps)
        board_name = _clean_text(board.get("name") or board.get("boardId") or f"BOARD-{idx + 1}")
        coord_raw = pcb.get("coordinate") if isinstance(pcb.get("coordinate"), dict) else {}
        coord = {
            key: _clean_text(coord_raw.get(key)).lower() for key in _SNAPSHOT_BASIS_REQUIRED
        }
        for key, aliases in _cpl_basis_alias.items():
            if coord.get(key) in aliases:
                coord[key] = aliases[coord[key]]
        unit = _normalize_unit(coord_raw.get("unit") or pcb.get("unit") or pcb.get("pcbUnit") or pcb.get("coordUnit") or "")
        missing = [key for key in _SNAPSHOT_BASIS_REQUIRED if not coord.get(key)]
        if not unit:
            missing.insert(0, "unit")
        if missing:
            board_basis_missing.append(f"{board_name}（缺 {'/'.join(missing)}）")
        else:
            snap_units.add(unit)
        usable_boards.append({
            "name": board_name,
            "id": _clean_text(board.get("boardId") or ""),
            "pcb_name": _clean_text(pcb.get("name") or ""),
            "unit": unit,
            "coord": coord,
            "components": comps,
            "basis_ok": not missing and unit in UNIT_TO_MM,
        })
    if comp_count == 0:
        return _fail_validation(result, "NOT_APPLICABLE", "工程快照没有 PCB 元件，无法执行坐标一致性校验")

    # 快照基准：至少一块板有完整声明才记录，供上层展示
    snap_basis_sample: Dict[str, str] = {}
    for b in usable_boards:
        if b["basis_ok"]:
            snap_basis_sample = dict(b["coord"], unit=b["unit"])
            break
    result["coordinateBasis"]["snapshot"] = snap_basis_sample
    result["unit"]["snapshot"] = sorted(snap_units)

    # 坐标基准无法确认 → 明确 UNVERIFIED（需求 4/10），不按数值猜单位
    if board_basis_missing:
        reason = (
            "工程快照未声明/未完整声明 PCB 坐标基准，无法确认单位与坐标/旋转语义（"
            + "；".join(board_basis_missing[:4])
            + ("…" if len(board_basis_missing) > 4 else "")
            + "）；不按坐标数值猜测单位，坐标一致性未验证（UNVERIFIED）。"
        )
        return _fail_validation(
            result, "UNVERIFIED", reason,
            issue={"code": "snapshot_basis_unverified", "severity": "unverified", "designator": "", "board": "",
                   "message": reason, "evidence": {"boards": board_basis_missing}},
        )
    if not cpl_x_unit or not cpl_y_unit:
        reason = "CPL 坐标单位未确认（表头与单元格均无单位），坐标一致性未验证（UNVERIFIED）。"
        return _fail_validation(
            result, "UNVERIFIED", reason,
            issue={"code": "cpl_unit_unverified", "severity": "unverified", "designator": "", "board": "",
                   "message": reason, "evidence": {"cplUnits": result["unit"]["cpl"]}},
        )
    if getattr(cpl, "axis_unit_conflict", False):
        reason = getattr(cpl, "unit_message", "") or "CPL X/Y 两轴单位不一致，坐标一致性未验证（UNVERIFIED）。"
        return _fail_validation(
            result, "UNVERIFIED", reason,
            issue={"code": "cpl_axis_unit_conflict", "severity": "unverified", "designator": "", "board": "",
                   "message": reason, "evidence": {"cplUnits": result["unit"]["cpl"]}},
        )
    # 基准语义逐项比对（任何缺失/不一致都不允许判 PASSED，只给 UNVERIFIED）
    basis_diffs: List[str] = []
    for key in _CPL_BASIS_REQUIRED:
        sv = snap_basis_sample.get(key, "")
        cv = cpl_basis.get(key, "")
        if not cv:
            basis_diffs.append(f"CPL 缺少 {key}")
        elif sv != cv:
            basis_diffs.append(f"{key} 不一致（快照={sv or '未声明'}，CPL={cv}）")
    if basis_diffs:
        reason = "坐标基准无法确认兼容：" + "；".join(basis_diffs) + "；坐标一致性未验证（UNVERIFIED）。"
        return _fail_validation(
            result, "UNVERIFIED", reason,
            issue={"code": "coordinate_basis_incompatible", "severity": "unverified", "designator": "", "board": "",
                   "message": reason,
                   "evidence": {"snapshotBasis": snap_basis_sample, "cplBasis": cpl_basis, "diffs": basis_diffs}},
        )

    # ---- 2) 建索引：按板卡身份 + 位号 ---- 
    def _norm_board_key(v: str) -> str:
        return re.sub(r"[\s_\-]+", "", _clean_text(v).lower())

    entries_by_ref: Dict[str, List[Dict[str, Any]]] = {}
    for b in usable_boards:
        board_keys = {_norm_board_key(b["name"]), _norm_board_key(b["id"]), _norm_board_key(b["pcb_name"])}
        board_keys.discard("")
        for comp in b["components"]:
            ref = _clean_text(comp.get("designator")).upper()
            if not ref:
                continue
            entries_by_ref.setdefault(ref, []).append({
                "board": b["name"],
                "boardKeys": board_keys,
                "unit": b["unit"],
                "x": _num_or_none(comp.get("x")),
                "y": _num_or_none(comp.get("y")),
                "rotation": _num_or_none(comp.get("rotation")),
                "rotationRaw": comp.get("rotation"),
                "layer": _normalize_side(comp.get("layer")),
                "layerRaw": comp.get("layer"),
            })

    cpl_by_ref: Dict[str, List[CplRow]] = {}
    for row in cpl.rows:
        ref = _clean_text(getattr(row, "designator", "")).upper()
        if ref:
            cpl_by_ref.setdefault(ref, []).append(row)

    issues: List[Dict[str, Any]] = result["issues"]
    matched_refs: List[str] = []
    mismatched_refs: List[str] = []
    unverified_refs: List[str] = []
    compared_refs: List[str] = []
    only_in_snapshot = sorted(set(entries_by_ref) - set(cpl_by_ref) - excluded)
    only_in_cpl = sorted(set(cpl_by_ref) - set(entries_by_ref) - excluded)
    result["onlyInSnapshot"] = only_in_snapshot
    result["onlyInCpl"] = only_in_cpl

    def add_issue(code: str, severity: str, ref: str, board: str, message: str, evidence: Dict[str, Any]) -> None:
        issues.append({
            "code": code, "severity": severity, "designator": ref, "board": board,
            "message": message, "evidence": evidence,
        })

    if only_in_snapshot:
        add_issue(
            "snapshot_only_designators", "unverified", "", "",
            f"工程快照有 {len(only_in_snapshot)} 个 PCB 位号未出现在 CPL 中：{'、'.join(only_in_snapshot[:8])}"
            + ("…" if len(only_in_snapshot) > 8 else "") + "；坐标一致性无法完整确认。",
            {"designators": only_in_snapshot},
        )
    if only_in_cpl:
        add_issue(
            "cpl_only_designators", "error", "", "",
            f"CPL 有 {len(only_in_cpl)} 个位号在工程快照 PCB 中找不到：{'、'.join(only_in_cpl[:8])}"
            + ("…" if len(only_in_cpl) > 8 else "") + "；坐标文件可能来自旧版本或其它工程。",
            {"designators": only_in_cpl},
        )

    # ---- 3) 逐位号比对 X/Y、旋转、层别 ----
    for ref in sorted(set(entries_by_ref) & set(cpl_by_ref)):
        if ref in excluded:
            continue
        entries = entries_by_ref[ref]
        rows = cpl_by_ref[ref]
        if len(rows) != 1:
            add_issue(
                "duplicate_cpl_designator", "error", ref, "",
                f"CPL 中位号 {ref} 出现 {len(rows)} 次，无法确定以哪一行为准，坐标一致性校验失败。",
                {"rows": [r.source_row for r in rows]},
            )
            mismatched_refs.append(ref)
            continue
        row = rows[0]
        row_board = _clean_text(getattr(row, "board", ""))
        if row_board:
            row_key = _norm_board_key(row_board)
            cand = [e for e in entries if row_key in e["boardKeys"]]
            if len(cand) != 1:
                add_issue(
                    "board_designator_mismatch", "error", ref, row_board,
                    f"CPL 位号 {ref} 标注板卡「{row_board}」，但工程快照中没有唯一匹配的板卡，无法确认对应器件。",
                    {"cplRow": row.source_row, "cplBoard": row_board,
                     "snapshotBoards": sorted({e["board"] for e in entries})},
                )
                mismatched_refs.append(ref)
                continue
            entry = cand[0]
        else:
            if len(entries) > 1:
                boards_text = "、".join(sorted({e["board"] for e in entries}))
                result["ambiguousDesignators"].append(ref)
                add_issue(
                    "ambiguous_designator", "error", ref, "",
                    f"位号 {ref} 在多块 PCB 板（{boards_text}）中同名出现，且 CPL 未提供板卡列；"
                    "不允许静默覆盖，坐标一致性校验失败。",
                    {"boards": sorted({e["board"] for e in entries}), "cplRow": row.source_row},
                )
                mismatched_refs.append(ref)
                continue
            entry = entries[0]

        compared_refs.append(ref)
        ref_issues_start = len(issues)
        board_name = entry["board"]
        pcb_unit = entry["unit"]
        pcb_x, pcb_y = entry["x"], entry["y"]
        cpl_x, cpl_y = row.x, row.y
        coord_error = _clean_text(getattr(row, "coord_error", ""))
        # 3.1 X/Y 坐标（必须同时存在且为有限数值；0/负数有效，空值不能当 0）
        if pcb_x is None or pcb_y is None:
            add_issue(
                "snapshot_missing_coordinate", "unverified", ref, board_name,
                f"位号 {ref} 工程快照 PCB 坐标缺失（x={entry.get('x')!r} 不可用或为空），无法完成坐标比对。",
                {"pcb": {"x": entry.get("x"), "y": entry.get("y"), "unit": pcb_unit}},
            )
        if coord_error or cpl_x is None or cpl_y is None:
            missing_axes = []
            if cpl_x is None:
                missing_axes.append("X")
            if cpl_y is None:
                missing_axes.append("Y")
            detail = coord_error or ("缺少 " + "/".join(missing_axes) + " 坐标" if missing_axes else "坐标无法解析")
            add_issue(
                "invalid_cpl_coordinate", "error", ref, board_name,
                f"CPL 第 {row.source_row} 行位号 {ref} 坐标不完整或非法：{detail}。"
                "生产 CPL 的 X 与 Y 必须同时存在且为有限合法数值（0/负数有效，空值不能当作 0）。",
                {"cpl": {"row": row.source_row, "x": cpl_x, "y": cpl_y, "coordError": coord_error}},
            )
        if pcb_x is not None and pcb_y is not None and cpl_x is not None and cpl_y is not None and not coord_error:
            pcb_x_mm = pcb_x * UNIT_TO_MM[pcb_unit]
            pcb_y_mm = pcb_y * UNIT_TO_MM[pcb_unit]
            cpl_x_mm = cpl_x * UNIT_TO_MM[cpl_x_unit]
            cpl_y_mm = cpl_y * UNIT_TO_MM[cpl_y_unit]
            dx = abs(cpl_x_mm - pcb_x_mm)
            dy = abs(cpl_y_mm - pcb_y_mm)
            if dx > tol + 1e-9 or dy > tol + 1e-9:
                add_issue(
                    "position_mismatch", "error", ref, board_name,
                    f"位号 {ref} 位置坐标不一致：工程快照 ({pcb_x:g}, {pcb_y:g}) {pcb_unit}"
                    f" ≈ ({pcb_x_mm:.4f}, {pcb_y_mm:.4f}) mm，CPL 第 {row.source_row} 行为 "
                    f"({cpl_x:g}, {cpl_y:g}) {cpl_x_unit} ≈ ({cpl_x_mm:.4f}, {cpl_y_mm:.4f}) mm，"
                    f"ΔX={dx:.4f} mm、ΔY={dy:.4f} mm，超过位置容差 {tol:g} mm；"
                    "可能工程里移动过器件但 CPL 未重新导出，或坐标文件来自旧版本。",
                    {
                        "pcb": {"x": pcb_x, "y": pcb_y, "unit": pcb_unit,
                                "xMm": round(pcb_x_mm, 4), "yMm": round(pcb_y_mm, 4), "board": board_name},
                        "cpl": {"x": cpl_x, "y": cpl_y, "xUnit": cpl_x_unit, "yUnit": cpl_y_unit,
                                "xMm": round(cpl_x_mm, 4), "yMm": round(cpl_y_mm, 4), "row": row.source_row},
                        "dxMm": round(dx, 4), "dyMm": round(dy, 4),
                        "distanceMm": round(math.hypot(dx, dy), 4),
                        "toleranceMm": tol,
                    },
                )
        # 3.2 旋转（按 mod 360 比较，0° 与 360° 等价）
        snap_rot = entry["rotation"]
        cpl_rot = _num_or_none(getattr(row, "rotation", None))
        if snap_rot is None or not _clean_text(getattr(row, "rotation_raw", "")):
            missing_side = "工程快照" if snap_rot is None else "CPL"
            add_issue(
                "missing_rotation", "unverified", ref, board_name,
                f"位号 {ref} {missing_side} 缺少可解析的旋转角，无法完成旋转一致性核对。",
                {"pcbRotation": entry.get("rotationRaw"), "cplRotation": row.rotation_raw, "row": row.source_row},
            )
        elif cpl_rot is None:
            add_issue(
                "missing_rotation", "unverified", ref, board_name,
                f"位号 {ref} CPL 旋转角「{row.rotation_raw}」无法解析，无法完成旋转一致性核对。",
                {"pcbRotation": entry.get("rotationRaw"), "cplRotation": row.rotation_raw, "row": row.source_row},
            )
        else:
            rd = _angle_diff_deg(snap_rot, cpl_rot)
            if rd > rot_tol + 1e-9:
                add_issue(
                    "rotation_mismatch", "error", ref, board_name,
                    f"位号 {ref} 旋转角不一致：工程快照为 {snap_rot:g}°，CPL 第 {row.source_row} 行为 "
                    f"{cpl_rot:g}°（按 mod 360 比较相差 {rd:.4f}°，超过容差 {rot_tol:g}°）。",
                    {"pcbRotation": snap_rot, "cplRotation": cpl_rot,
                     "pcbRotationMod360": round(snap_rot % 360.0, 4),
                     "cplRotationMod360": round(cpl_rot % 360.0, 4),
                     "diffDeg": round(rd, 4), "toleranceDeg": rot_tol, "row": row.source_row},
                )
        # 3.3 层别（Top/Bottom）
        snap_side = entry["layer"]
        cpl_side = _normalize_side(row.layer)
        if not snap_side or not cpl_side:
            missing_side = "工程快照" if not snap_side else "CPL"
            add_issue(
                "missing_layer", "unverified", ref, board_name,
                f"位号 {ref} {missing_side} 层别缺失或无法识别（快照「{entry.get('layerRaw') or ''}」，"
                f"CPL「{row.layer or ''}」），无法完成层别一致性核对。",
                {"pcbLayer": entry.get("layerRaw"), "cplLayer": row.layer, "row": row.source_row},
            )
        elif snap_side != cpl_side:
            add_issue(
                "layer_mismatch", "error", ref, board_name,
                f"位号 {ref} 贴装面不一致：工程快照为 {snap_side} 面，CPL 第 {row.source_row} 行为 {cpl_side} 面。",
                {"pcbLayer": snap_side, "cplLayer": cpl_side, "row": row.source_row},
            )

        ref_issues = issues[ref_issues_start:]
        if any(i["severity"] == "error" for i in ref_issues):
            mismatched_refs.append(ref)
        elif ref_issues:
            unverified_refs.append(ref)
        else:
            matched_refs.append(ref)

    result["compared"] = len(compared_refs)
    result["comparedDesignators"] = compared_refs
    result["matched"] = len(matched_refs)
    result["mismatched"] = len(mismatched_refs)
    result["unverifiedCount"] = len(unverified_refs)
    result["matchedDesignators"] = matched_refs
    result["mismatchedDesignators"] = mismatched_refs

    error_issues = [i for i in issues if i["severity"] == "error"]
    unverified_issues = [i for i in issues if i["severity"] == "unverified"]
    if error_issues:
        first = error_issues[0]["message"]
        more = f"（另有 {len(error_issues) - 1} 项）" if len(error_issues) > 1 else ""
        result["status"] = "FAILED"
        result["checked"] = True
        result["reason"] = first + more
        return result
    if unverified_issues or not compared_refs:
        if not compared_refs:
            result["reason"] = "CPL 与工程快照没有可共同比对的位号，坐标一致性未验证（UNVERIFIED）。"
        else:
            result["reason"] = unverified_issues[0]["message"]
        result["status"] = "UNVERIFIED"
        result["checked"] = False
        return result
    result["status"] = "PASSED"
    result["checked"] = True
    result["reason"] = ""
    return result


def snapshot_validation_summary(check: Optional[Dict[str, Any]], *, max_issues: int = 20) -> Dict[str, Any]:
    """裁剪成可写入 manifest / HTTP 响应的 cplSnapshotValidation 摘要（保留必需字段）。"""
    data = check if isinstance(check, dict) else {}
    issues = list(data.get("issues") or [])
    status = _clean_text(data.get("status")).upper()
    if status not in {"PASSED", "FAILED", "UNVERIFIED", "NOT_APPLICABLE"}:
        status = "NOT_APPLICABLE"
    return {
        "status": status,
        "checked": bool(data.get("checked")) if status in {"PASSED", "FAILED"} else False,
        "matched": int(data.get("matched") or 0),
        "mismatched": int(data.get("mismatched") or 0),
        "unverifiedCount": int(data.get("unverifiedCount") or 0),
        "issues": issues[:max_issues],
        "issueCount": len(issues),
        "unit": data.get("unit") or {"snapshot": [], "cpl": {"x": "", "y": ""}},
        "tolerance": data.get("tolerance") or {
            "positionMm": COORD_TOLERANCE_MM, "rotationDeg": ROTATION_TOLERANCE_DEG,
            "source": COORD_TOLERANCE_SOURCE,
        },
        "reason": str(data.get("reason") or ""),
        "compared": int(data.get("compared") or 0),
        "mismatchedDesignators": list(data.get("mismatchedDesignators") or []),
        "ambiguousDesignators": list(data.get("ambiguousDesignators") or []),
        "onlyInSnapshot": list(data.get("onlyInSnapshot") or []),
        "onlyInCpl": list(data.get("onlyInCpl") or []),
        "ignoredDesignators": list(data.get("ignoredDesignators") or []),
        "coordinateBasis": data.get("coordinateBasis") or {"snapshot": {}, "cpl": {}},
    }


def snapshot_validation_brief(check: Dict[str, Any], *, max_items: int = 4) -> str:
    """把 FAILED/UNVERIFIED 的坐标校验结果压成一句阻断/提示说明（报错与 finding 共用）。"""
    issues = list(check.get("issues") or [])
    errors = [i for i in issues if i.get("severity") == "error"] or issues
    parts = [str(i.get("message") or "").strip() for i in errors[:max_items] if i.get("message")]
    text = "；".join(parts)
    if len(errors) > max_items:
        text += f"（另有 {len(errors) - max_items} 项）"
    return text


def coordinate_mismatch_message(mismatch: Dict[str, Any], tolerance_mm: float = COORD_TOLERANCE_MM) -> str:
    """兼容旧调用：把 position_mismatch 证据整理成中文说明。"""
    pcb = mismatch.get("pcb") or {}
    cpl = mismatch.get("cpl") or {}
    ref = _clean_text(mismatch.get("designator")) or "（未知位号）"
    return (
        f"位号 {ref} 工程快照 PCB 坐标为 ({pcb.get('x')}, {pcb.get('y')}) {pcb.get('unit')}"
        f" ≈ ({pcb.get('xMm')}, {pcb.get('yMm')}) mm，坐标文件为 ({cpl.get('x')}, {cpl.get('y')}) "
        f"{cpl.get('xUnit') or ''} ≈ ({cpl.get('xMm')}, {cpl.get('yMm')}) mm，"
        f"ΔX={mismatch.get('dxMm')} mm、ΔY={mismatch.get('dyMm')} mm，超过容差 {tolerance_mm:g} mm；"
        "可能是工程里移动过器件但 CPL 未重新导出，或坐标文件来自旧版本。"
    )


def coordinate_check_summary(check: Optional[Dict[str, Any]], *, max_mismatches: int = 20) -> Dict[str, Any]:
    """兼容旧命名：转调 snapshot_validation_summary。"""
    return snapshot_validation_summary(check, max_issues=max_mismatches)


def coordinate_mismatch_text(check: Dict[str, Any]) -> str:
    """兼容旧命名：转调 snapshot_validation_brief。"""
    return snapshot_validation_brief(check)


def _leading_prefix(designator: str) -> str:
    match = re.match(r"^([A-Za-z]+)", designator or "")
    return match.group(1).upper() if match else ""


def _raw_supplier_footprint(item: BomItem) -> str:
    """从 BOM 原始行提取“供应商封装”列（若导出文件带了该列）。"""
    parts: List[str] = []
    for key, value in (getattr(item, "raw", None) or {}).items():
        k = str(key or "").strip().lower()
        if value and any(tok in k for tok in ("supplier footprint", "supplier_footprint", "供应商封装")):
            parts.append(str(value))
    return " ".join(parts)


def _explicit_assembly_method(item: BomItem) -> str:
    """读取用户/BOM 原始行显式声明的装配方式：返回 smt / through_hole / dnp / optional / ""。

    仅在明确写有装配方式列时生效（如“装配方式=插件/手焊/贴片”）；普通备注不参与，
    避免把描述文字里的“贴片”误当策略。
    """
    found: List[str] = []
    for key, value in (getattr(item, "raw", None) or {}).items():
        k = str(key or "").strip().lower()
        if not value or not any(tok in k for tok in _ASSEMBLY_POLICY_KEYS):
            continue
        found.append(str(value).strip().lower())
    if not found:
        return ""
    text = " ".join(found)
    if any(tok in text for tok in ("dnp", "不贴", "not fitted", "do not populate")):
        return "dnp"
    if any(tok in text for tok in ("选装", "可选", "optional")):
        return "optional"
    is_smt = any(tok in text for tok in ("smt", "贴片", "表面贴", "smd"))
    is_tht = any(tok in text for tok in (
        "插件", "直插", "通孔", "tht", "dip", "through hole", "through-hole", "手焊", "手工焊", "人工", "hand solder",
    ))
    if is_smt and not is_tht:
        return "smt"
    if is_tht and not is_smt:
        return "through_hole"
    # 同时出现贴片/插件或含义不明：不猜，交给人工确认
    return "ambiguous"


def classify_bom_item(item: BomItem) -> str:
    """判断 BOM 行对 SMT 坐标核对的角色。

    返回：``smt``（明确贴片，参与核对）、``zero_qty``、``dnp``、``optional``、
    ``test_or_mechanical``、``through_hole``、``needs_review``（封装缺失/冲突，需人工确认）。
    只有 ``smt`` 会要求必须在 CPL 中出现。
    """
    if item.quantity is not None and item.quantity == 0:
        return "zero_qty"
    if item.assembly_status == "dnp":
        return "dnp"
    if item.assembly_status == "optional":
        return "optional"
    # 原则 1：明确用户装配策略优先
    explicit = _explicit_assembly_method(item)
    if explicit in {"dnp", "optional", "smt", "through_hole"}:
        return explicit
    if explicit == "ambiguous":
        return "needs_review"
    cat = (item.category or "").strip()
    if cat in _NON_SMT_CATEGORIES:
        return "test_or_mechanical"
    if _leading_prefix((item.designators or [""])[0]) in {"TP", "MH", "MT"}:
        return "test_or_mechanical"
    fp = ((item.footprint or "") + " " + _raw_supplier_footprint(item)).lower()
    if any(hint in fp for hint in _THROUGH_HOLE_HINTS):
        return "through_hole"
    if not fp.strip():
        # 原则 2：无法从封装确认时提示人工确认，不凭位号前缀默认算贴片
        return "needs_review"
    # 原则 3：明确贴片特征或至少不是通孔特征，才按 SMT 参与坐标核对
    if any(hint in fp for hint in _SMD_FOOTPRINT_HINTS):
        return "smt"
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
        "needsReview": 0,
    }
    role_key = {
        "dnp": "dnp", "optional": "optional", "through_hole": "throughHole",
        "test_or_mechanical": "testOrMechanical", "zero_qty": "zeroQty", "needs_review": "needsReview",
    }
    expected_smt: List[str] = []
    for item in items:
        role = classify_bom_item(item)
        if role == "needs_review":
            refs = list(item.designators or [])
            issues.append(_issue(
                "Warning", "assembly_class_unknown", refs,
                f"位号 {'、'.join(refs) or '（无位号）'} 的封装为空或装配方式无法确认，"
                "不能自动判定为 SMT 贴片，也不强求出现在坐标文件；请人工确认装配方式（贴片/插件/手焊）。",
                "在 BOM 补全封装/供应商封装，或在 EDA/BOM 中明确标注装配方式后重新检查。",
                item.row_number,
            ))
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
        # 任务 02：只要求“实际进入生产贴装”的位号 X/Y 完整；BOM 明确标为 DNP/选装/手焊/测试点结构件/
        # 0 数量的非贴装器件不因缺坐标误阻断合法任务（它们已在上面给出对应 Warning/Info）。
        role = roles.get(row.designator)
        non_placed = (
            row.designator in bom_by_ref
            and role in {"dnp", "optional", "through_hole", "test_or_mechanical", "zero_qty", "needs_review"}
        )
        if (row.x is None or row.y is None) and not non_placed:
            detail = getattr(row, "coord_error", "") or ""
            issues.append(_issue(
                "Error", "invalid_coordinate", [row.designator],
                detail or (
                    f"坐标文件位号 {row.designator} 的 X/Y 坐标缺失或无法解析（行 {row.source_row}）；"
                    "生产 CPL 要求 X、Y 同时存在且为有限合法数值（0/负数有效，空值不能当作 0）。"
                ),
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
        f"数量为 0 {reasons.get('zeroQty', 0)}、待人工确认 {reasons.get('needsReview', 0)}",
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
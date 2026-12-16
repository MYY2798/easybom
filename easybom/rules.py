"""BOM 审计规则。"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .model import (
    PREFIX_CATEGORY,
    EXTRA_PREFIX_CATEGORY,
    BomItem,
    CAPACITOR_CATEGORIES,
    DIODE_CATEGORIES,
    TRANSISTOR_CATEGORIES,
    FUSE_CATEGORIES,
    base_category,
    _category_by_text,
)
from .supplier import LOOKUP_ERROR_KEY, SupplierProvider, fetch_infos

DESIGNATOR_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
PLACEHOLDER_RE = re.compile(r"^\{.*!.*\}$|manufacturer\s*part\s*!", re.IGNORECASE)
# 料号列里表达“不装/无”的占位值，不参与任何料号级判定。
_NON_PART_MPN = {"NC", "N/C", "N.C.", "DNP", "NF", "N/A", "NA", "NO FIT"}

# 规则集版本：报告里带上它，读报告的人能确认“这份结论是哪套规则跑出来的”。
# 新增/删除规则或调整严重程度时递增版本号，并同步下面的登记表。
RULESET_VERSION = "1.3.0"

# 离线规则登记表（规则名 -> 严重级别），只用于报告标注与一致性自检，
# 判定逻辑仍在各自规则函数里，不从这里驱动。
RULESET_LEVELS: Dict[str, str] = {
    "quantity_invalid": "Error",
    "quantity_unparseable": "Warning",
    "missing_purchase_info": "Error",
    "unresolved_placeholder": "Warning",
    "missing_manufacturer_pn": "Info",
    "purchase_key_missing": "Warning",
    "missing_supplier_pn": "Info",
    "missing_footprint": "Warning",
    "missing_value": "Warning",
    "comment_value_mismatch": "Warning",
    "footprint_category_mismatch": "Warning",
    "missing_category": "Info",
    "quantity_ref_mismatch": "Warning",
    "designator_prefix_mismatch": "Info",
    "invalid_designator": "Warning",
    "duplicate_designator": "Error",
    "designator_gap": "Info",
    "duplicate_part_row": "Info",
    "mpn_conflict": "Warning",
    "zero_qty_unmarked": "Warning",
    "dnp_marked": "Info",
    "alternative_missing_condition": "Warning",
    "param_spec_missing": "Info",
    "polarity_note_missing": "Info",
    "mpn_series_only": "Warning",
}


# 规则中文名：给采购核对表这类非技术读者看的表用，报告里仍保留英文规则键便于追溯。
# 与 RULESET_LEVELS、SUPPLY_RULE_LEVEL 一一对应，新增规则时三处一起补。
RULE_TITLES: Dict[str, str] = {
    "quantity_invalid": "数量非法",
    "quantity_unparseable": "数量无法识别",
    "missing_purchase_info": "缺少采购信息",
    "unresolved_placeholder": "料号未回填",
    "missing_manufacturer_pn": "缺少制造商料号",
    "purchase_key_missing": "没有任何可采购料号",
    "missing_supplier_pn": "缺少供应商料号",
    "missing_footprint": "缺少封装",
    "missing_value": "缺少参数值",
    "comment_value_mismatch": "备注与参数值不一致",
    "footprint_category_mismatch": "封装与器件类别矛盾",
    "missing_category": "缺少分类",
    "quantity_ref_mismatch": "数量与位号数不一致",
    "designator_prefix_mismatch": "位号前缀与类别不符",
    "invalid_designator": "位号格式非法",
    "duplicate_designator": "位号重复",
    "designator_gap": "位号跳号",
    "duplicate_part_row": "重复物料行",
    "mpn_conflict": "同料号封装冲突",
    "zero_qty_unmarked": "零数量未标注状态",
    "dnp_marked": "禁贴或选装器件",
    "alternative_missing_condition": "替代料缺批准条件",
    "param_spec_missing": "关键参数不完整",
    "polarity_note_missing": "极性方向未注明",
    "mpn_series_only": "料号疑似系列名",
    "part_not_found": "料号查不到",
    "part_lifecycle_risk": "停产或生命周期风险",
    "stock_insufficient": "库存不足",
    "moq_below": "低于起订量",
    "price_missing": "缺少价格",
    "single_source": "单一来源",
    "rohs_risk": "RoHS 风险",
    "footprint_supplier_mismatch": "官方封装与 BOM 不符",
}


def rule_title(rule: str) -> str:
    """规则键转中文名；规则包规则取 ``pack:包名:标题`` 的最后一段。"""
    if rule.startswith("pack:"):
        parts = rule.split(":", 2)
        return parts[2] if len(parts) == 3 else rule
    return RULE_TITLES.get(rule, rule)


# 规则对应的建议动作：写给采购/硬件同事的执行指令，动词开头、一句话说得清。
# 与 RULE_TITLES 一一对应；同一料号命中多条规则时按顺位去重合并。
RULE_ACTIONS: Dict[str, str] = {
    "quantity_invalid": "核实数量填写",
    "quantity_unparseable": "把数量改成纯数字",
    "missing_purchase_info": "补封装与料号",
    "unresolved_placeholder": "回填真实料号",
    "missing_manufacturer_pn": "补制造商料号",
    "purchase_key_missing": "补制造商料号或立创编号",
    "missing_supplier_pn": "补供应商料号",
    "missing_footprint": "补封装",
    "missing_value": "补参数值",
    "comment_value_mismatch": "统一备注与参数值",
    "footprint_category_mismatch": "核对封装与器件类别",
    "missing_category": "补器件分类",
    "quantity_ref_mismatch": "数量与位号数对齐",
    "designator_prefix_mismatch": "核对位号前缀",
    "invalid_designator": "修正位号格式",
    "duplicate_designator": "重命名重复位号",
    "designator_gap": "确认跳号是否漏件",
    "duplicate_part_row": "合并重复物料行",
    "mpn_conflict": "统一同料号的封装",
    "zero_qty_unmarked": "确认零数量是禁贴还是漏贴",
    "dnp_marked": "采购贴装时排除，确认装配变体",
    "alternative_missing_condition": "补替代料批准状态与适用条件",
    "param_spec_missing": "补充精度、功率或耐压等关键参数",
    "polarity_note_missing": "对照封装与装配图确认极性方向",
    "mpn_series_only": "补完整订货号后缀",
    "part_not_found": "核对料号或换替代料",
    "part_lifecycle_risk": "确认停产并备替代料",
    "stock_insufficient": "补库存或换供应商",
    "moq_below": "按起订量凑单或换供应商",
    "price_missing": "向供应商询价",
    "single_source": "开发第二来源",
    "rohs_risk": "索取 RoHS 报告",
    "footprint_supplier_mismatch": "按官方封装修正 BOM",
}


def rule_action(rule: str) -> str:
    if rule.startswith("pack:"):
        return "按规则包要求核对"
    """规则键转建议动作；未登记时返回空串，由调用方决定是否展示。"""
    return RULE_ACTIONS.get(rule, "")


def ruleset_info() -> str:
    """返回可写进报告的规则集说明，例如 ``v1.1.0（离线 18 条 / 供应链 8 条）``。

    各级别条数按登记表现算，避免版本号与统计手工维护后对不上。
    """
    # SUPPLY_RULE_LEVEL 在本模块下方定义，调用时已存在，直接引用即可。
    levels = ("Error", "Warning", "Info")
    offline = "、".join(
        f"{level} {sum(1 for v in RULESET_LEVELS.values() if v == level)}" for level in levels
    )
    supply = "、".join(
        f"{level} {sum(1 for v in SUPPLY_RULE_LEVEL.values() if v == level)}" for level in levels
    )
    return (
        f"v{RULESET_VERSION}（离线 {len(RULESET_LEVELS)} 条：{offline}；"
        f"供应链 {len(SUPPLY_RULE_LEVEL)} 条：{supply}）"
    )


@dataclass
class AuditIssue:
    level: str
    rule: str
    designators: List[str]
    message: str
    suggestion: str
    source_file: str = ""
    row_number: int = 0


def _designator_prefix(designator: str) -> Tuple[str, int] | None:
    match = DESIGNATOR_RE.match(designator)
    if not match:
        return None
    return match.group(1).upper(), int(match.group(2))


def _is_placeholder(text: str) -> bool:
    """识别 EDA 未回填的模板占位料号/参数。"""
    return bool(text and PLACEHOLDER_RE.search(text))


def _normalize_value(text: str) -> str:
    """用于 Comment/Value 粗比对的归一化文本。"""
    return re.sub(r"\s+", "", text.lower().replace("Ω", "ohm"))


def _value_key(item: BomItem) -> str:
    """把参数值归一成可比较的键：阻容按数值，其余按去空白文本。

    10k 与 10kΩ、100nF 与 0.1uF 是同一颗料的不同写法，不能当成“参数不同”。
    """
    value = (item.value or "").strip()
    if not value:
        return ""
    canonical = _passive_canonical(value, base_category(item.category))
    if canonical is not None:
        return f"{canonical:.12g}"
    return _normalize_value(value)


def _looks_like_part_number(text: str) -> bool:
    """粗判一列内容是不是完整料号（如 SY8089AAAC、XL2EL89COI-111YLC-24M）。

    嘉立创 EDA 常把料号写在 Comment 列、把参数写在 Value 列，这种“料号 vs 参数”
    本来就不是同一维度，不该按“备注与参数不一致”报错。只有两边都是参数写法
    （10kΩ、100nF、SS34）时才比对。
    """
    blob = (text or "").strip()
    if len(blob) < 6 or " " in blob:
        return False
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-_./+]*", blob):
        return False
    digits = sum(ch.isdigit() for ch in blob)
    letters = sum(ch.isalpha() for ch in blob)
    return digits >= 2 and letters >= 2


# ---- 被动器件参数归一：电阻(Ω)、电容(F) 不同写法换算成基数单位数值，仅用于一致性比对 ----

_RESISTOR_UNIT = {"m": 1e-3, "k": 1e3, "meg": 1e6, "": 1.0}
_CAPACITOR_UNIT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0}
_INDUCTOR_UNIT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0}


def _parse_resistor(text: str) -> Optional[float]:
    """解析电阻文本为欧姆值；识别不出返回 None。

    覆盖写法：10k / 10kΩ / 10K / 10000Ω / 4.7MΩ；三位数码法 103 = 10×10³ Ω；
    R 位小数写法 4R7 = 4.7Ω、0R = 0Ω。
    """
    raw = re.sub(r"\s+", "", text.lower().replace("ω", "ohm").replace("Ω", "ohm"))
    if not raw:
        return None
    code = re.match(r"^(\d{3})$", raw)
    if code:
        sig, exp = int(code.group(1)[:2]), int(code.group(1)[2])
        return sig * 10 ** exp
    r_notation = re.match(r"^(\d+)r(\d+)$", raw)
    if r_notation:
        return float(f"{r_notation.group(1)}.{r_notation.group(2)}")
    match = re.match(r"^(\d+(?:\.\d+)?)(m|k|meg)?(?:ohm|r)?$", raw)
    if not match:
        return None
    return float(match.group(1)) * _RESISTOR_UNIT[match.group(2) or ""]


def _parse_capacitor(text: str) -> Optional[float]:
    """解析电容文本为法拉值；识别不出返回 None。

    覆盖写法：100nF / 0.1uF / 100000pF / 22uF；三位数码法 104 = 10×10⁴ pF。
    """
    raw = re.sub(r"\s+", "", text.lower().replace("µ", "u"))
    if not raw:
        return None
    code = re.match(r"^(\d{3})$", raw)
    if code:
        sig, exp = int(code.group(1)[:2]), int(code.group(1)[2])
        return sig * 10 ** exp * 1e-12
    match = re.match(r"^(\d+(?:\.\d+)?)(p|n|u|m)?f?$", raw)
    if not match:
        return None
    return float(match.group(1)) * _CAPACITOR_UNIT[match.group(2) or ""]


def _parse_inductor(text: str) -> Optional[float]:
    """解析电感文本为亨利值；识别不出返回 None。

    覆盖写法：10uH / 4.7μH / 100nH / 2.2mH / 10u；R 位小数写法 4R7 = 4.7uH。
    必须带 H 或 p/n/u/m 单位，避免把纯数字误当亨利值。
    """
    raw = re.sub(r"\s+", "", text.lower().replace("μ", "u").replace("µ", "u"))
    if not raw:
        return None
    r_notation = re.match(r"^(\d+)r(\d+)(p|n|u|m)?h?$", raw)
    if r_notation:
        value = float(f"{r_notation.group(1)}.{r_notation.group(2)}")
        return value * _INDUCTOR_UNIT.get(r_notation.group(3) or "u", 1e-6)
    match = re.match(r"^(\d+(?:\.\d+)?)(p|n|u|m)?h$", raw)
    if match:
        return float(match.group(1)) * _INDUCTOR_UNIT[match.group(2) or ""]
    # 10u / 100n 这类省略 H 的写法只在带明确单位前缀时接受
    unit_only = re.match(r"^(\d+(?:\.\d+)?)(p|n|u|m)$", raw)
    if unit_only:
        return float(unit_only.group(1)) * _INDUCTOR_UNIT[unit_only.group(2)]
    return None


def _passive_canonical(text: str, category: str) -> Optional[float]:
    """按器件类别选择电阻/电容/电感解析；类别不明时返回 None，不猜。

    电容族（普通/铝电解/钽/薄膜）都走同一容值解析；子类不改变数值单位口径。
    """
    if category == "电阻":
        return _parse_resistor(text)
    if category in CAPACITOR_CATEGORIES:
        return _parse_capacitor(text)
    if "电感" in (category or ""):
        return _parse_inductor(text)
    return None


def _passive_equivalent(left: str, right: str, category: str) -> bool:
    """两条被动器件参数是否等价（同量级数值一致，容差 2%）；任一解析不出则视为不等价。"""
    a = _passive_canonical(left, category)
    b = _passive_canonical(right, category)
    if a is None or b is None:
        return False
    return abs(a - b) <= max(1e-12, 0.02 * max(abs(a), abs(b)))


def _prefix_category(designator: str) -> str:
    """按位号字母前缀推断分类；前缀未登记时返回空串。

    与 model.infer_category 用同一套前缀表（含 EXTRA：USB/CN/LDO/BZ…），
    否则 USB1 这类位号会因“前缀表没有”而漏掉真正的类别冲突。
    """
    match = re.match(r"^([A-Za-z]+)", designator)
    if not match:
        return ""
    token = match.group(1).upper()
    return PREFIX_CATEGORY.get(token, "") or EXTRA_PREFIX_CATEGORY.get(token, "")


def _footprint_size(footprint: str) -> str:
    """取封装的尺寸码（0402/0603/SOT23…），取不到时退回封装族名。

    同一料号挂在 C0603 与 R0603 上不是封装冲突——尺寸一样、焊盘一样，只是库命名不同；
    挂在 0402 与 0603 上才是真冲突（贴片机会贴错位置）。
    """
    base = _normalize_footprint(footprint)
    match = re.search(r"(?<!\d)(\d{4})(?!\d)", base) or re.search(r"(?<!\d)(\d{3})(?!\d)", base)
    if match:
        return match.group(1)
    return _footprint_family(footprint)


def _normalize_footprint(footprint: str) -> str:
    """封装归一化：去空白小写，并去掉平台给同封装追加的 `_序号` 后缀。"""
    base = _normalize_value(footprint)
    return re.sub(r"_\d+$", "", base)


def _footprint_family(footprint: str) -> str:
    """取封装主类型（按 -/_ 切分的首段），忽略长宽尺寸与平台序号后缀。"""
    base = _normalize_footprint(footprint)
    return re.split(r"[-_]", base)[0]


# 常见贴片阻容/电感/LED 的英制尺寸码（同时列出毫米长宽，用于识别只写尺寸不写码的封装名）
_IMPERIAL_DIMS = {
    "0201": (0.6, 0.3),
    "0402": (1.0, 0.5),
    "0603": (1.6, 0.8),
    "0805": (2.0, 1.25),
    "1206": (3.2, 1.6),
    "1210": (3.2, 2.5),
    "1812": (4.5, 3.2),
    "2010": (5.0, 2.5),
    "2512": (6.3, 3.2),
    "1008": (2.5, 2.0),
    "2220": (5.7, 5.0),
    "2835": (2.8, 3.5),
    "3030": (3.0, 3.0),
    "3528": (3.5, 2.8),
    "5050": (5.0, 5.0),
}
_CHIP_CODE_RE = re.compile(
    r"(?<!\d)(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512|1008|2220|2835|3030|3528|5050)(?!\d)"
)


def _imperial_from_dims(length: float, width: float) -> str:
    """把毫米尺寸（L×W）反查成英制尺寸码；对不上任何常见尺寸时返回空串。"""
    hi, lo = max(length, width), min(length, width)
    for code, (a, b) in _IMPERIAL_DIMS.items():
        if abs(hi - a) <= 0.2 and abs(lo - b) <= 0.2:
            return code
    return ""


def _package_key(text: str) -> str:
    """把「立创商城封装名」或「嘉立创 EDA 封装名」归一成同一个可比对的键。

    返回空串表示识别不了（例如商城只写 ``SMD`` / ``插件``，或 EDA 封装名是厂商自定名），
    此时调用方应放弃判定而不是猜。键的形态：

    - ``chip:0603`` / ``chip:1008``：贴片阻容、LED、保险丝等按尺寸码归一的封装；
    - ``xtal:3.2x1.5`` / ``xtal:hc49``：晶振按外形尺寸归一；
    - ``sma`` / ``smb`` / ``smc`` / ``sod123`` / ``sot23:5`` / ``to252``：二极管、三极管、功率封装；
    - ``so:8`` / ``qfp:48`` / ``leadless:32`` / ``tsop:54`` / ``dip:8``：IC 封装（``kind:引脚数``，
      引脚数未知时只写 ``kind``，比对时视为兼容）。

    这些规则来自真实工程实测（S13 梁山派等）里 LCSC 封装名与 EDA 封装名的对照，
    只做**保守**归一：拿不准的一律返回空串不判，宁可漏报也不把正常板刷成误报。
    """
    t = str(text or "").strip().lower()
    if not t:
        return ""
    t = t.replace("（", "(").replace("）", ")").replace("，", ",")
    t = re.sub(r"\s+", "", t)

    # 1) 晶振：SMD3215-2P / SMD-3225 或 EDA 的 crystal-smd_l3.2-w1.5
    if any(tok in t for tok in ("crystal", "xtal", "hc-49", "hc49")) or re.search(r"smd-?\d{4}", t):
        if "hc-49" in t or "hc49" in t:
            return "xtal:hc49"
        a = b = None
        m = re.search(r"smd-?(\d{2})(\d{2})", t)
        if m:
            a, b = int(m.group(1)) / 10, int(m.group(2)) / 10
        else:
            m = re.search(r"(?<!\d)(\d{2})(\d{2})(?!\d)", t)
            if m:
                a, b = int(m.group(1)) / 10, int(m.group(2)) / 10
            else:
                m = re.search(r"l(\d+(?:\.\d+)?)-w(\d+(?:\.\d+)?)", t)
                if m:
                    a, b = float(m.group(1)), float(m.group(2))
        if a is None or b is None:
            return ""
        hi, lo = max(a, b), min(a, b)
        return f"xtal:{hi:g}x{lo:g}"

    # 2) 二极管 / 三极管 / 功率封装（JEDEC 别名）
    if re.search(r"do-?214ac|(?<![a-z0-9])sma(?![a-z0-9])", t):
        return "sma"
    if re.search(r"do-?214aa|(?<![a-z0-9])smb(?![a-z0-9])", t):
        return "smb"
    if re.search(r"do-?214ab|(?<![a-z0-9])smc(?![a-z0-9])", t):
        return "smc"
    if re.search(r"(?<![a-z0-9])do-?41(?![0-9])", t):
        return "do41"
    if "do-201ad" in t or "do201ad" in t:
        return "do201ad"
    if re.search(r"(?<![a-z0-9])do-?15(?![0-9a-z])", t):
        return "do15"
    if "minimelf" in t or "melf" in t or re.search(r"(?<![a-z0-9])ll-?34(?![0-9])", t):
        return "melf"
    m = re.search(r"(?<![a-z])sod-?(\d{2,3})(?:fl|f|w)?(?![a-z0-9])", t)
    if m:
        return f"sod{m.group(1)}"
    m = re.search(r"(?<![a-z])sot-?(\d{2,3})(?:-?(\d)l?p?)?", t)
    if m:
        base, suffix = m.group(1), m.group(2)
        if base == "23":
            return f"sot23:{suffix or '3'}"
        if base == "363":
            return "sot23:6"
        return f"sot{base}"
    if re.search(r"(?<![a-z])to-?220f?(?![0-9])", t):
        return "to220"
    if re.search(r"(?<![a-z])to-?252(?![0-9])|(?<![a-z])dpak(?![a-z])", t):
        return "to252"
    if re.search(r"(?<![a-z])to-?263(?![0-9])|(?<![a-z])d2pak(?![a-z])", t):
        return "to263"
    if re.search(r"(?<![a-z])to-?247(?![0-9])", t):
        return "to247"
    if re.search(r"(?<![a-z])to-?277(?![0-9])", t):
        return "to277"
    if re.search(r"(?<![a-z])to-?92(?![0-9])", t):
        return "to92"

    # 3) 无引脚封装 DFN/QFN/WSON/SON 统一为 leadless（命名各家混用，引脚数才是硬信息）
    m = re.search(r"(?<![a-z])(wdfn|udfn|xdfn|dfn|wqfn|vqfn|tqfn|uqfn|qfn|wson|uson|son)(?![a-z])", t)
    if m:
        rest = t[m.end():]
        size = re.match(r"-?(\d{4})(?!\d)", rest)   # DFN1006 之类 4 位是尺寸码不是引脚数
        if size:
            rest = rest[size.end():]
        pins = re.match(r"[-_]?(\d{1,3})l?(?![0-9])", rest)
        return f"leadless:{pins.group(1)}" if pins else "leadless"

    # 4) 其它 IC 封装：kind + 可选引脚数
    ic_kind = None
    m = re.search(
        r"(?<![a-z])(soic|sop|so|htssop|etssop|tssop|ssop|qsop|msop|lqfp|tqfp|qfp|sqfp|tsop|pdip|dip|sip|plcc|vfbga|lbga|fbga|bga|lga)(?![a-z])",
        t,
    )
    if m:
        raw_kind = m.group(1)
        kind = {
            "soic": "so", "sop": "so", "so": "so",
            "htssop": "tssop", "etssop": "tssop", "tssop": "tssop",
            "ssop": "ssop", "qsop": "ssop", "msop": "msop",
            "lqfp": "qfp", "tqfp": "qfp", "qfp": "qfp", "sqfp": "qfp",
            "tsop": "tsop", "pdip": "dip", "dip": "dip", "sip": "sip",
            "plcc": "plcc", "vfbga": "bga", "lbga": "bga", "fbga": "bga", "bga": "bga", "lga": "lga",
        }[raw_kind]
        rest = t[m.end():]
        pins = re.match(r"[-_]?(\d{1,3})(?![0-9])", rest)
        ic_kind = f"{kind}:{pins.group(1)}" if pins else kind
    if ic_kind is not None:
        return ic_kind

    # 5) 贴片尺寸码（含 F0603 / led0402-rd / C0603 这类带前缀的 EDA 封装名）
    m = _CHIP_CODE_RE.search(t)
    if m:
        return f"chip:{m.group(1)}"

    # 6) 只写了毫米尺寸的 EDA 封装（如 ind-smd_l2.5-w2.0）→ 反查英制尺寸码
    m = re.search(r"l(\d+(?:\.\d+)?)-w(\d+(?:\.\d+)?)", t)
    if m:
        code = _imperial_from_dims(float(m.group(1)), float(m.group(2)))
        if code:
            return f"chip:{code}"
    return ""


def _footprint_compatible(supplier_package: str, bom_footprint: str) -> Optional[bool]:
    """商城封装与 BOM 封装是否兼容：True 兼容 / False 明显打架 / None 识别不了不判。

    ``kind:引脚数`` 的键若有一方引脚数未知，只比 kind（兼容）；两边引脚数都有且不同才判打架。
    """
    a = _package_key(supplier_package)
    b = _package_key(bom_footprint)
    if not a or not b:
        return None
    if a == b:
        return True
    ka, _, pa = a.partition(":")
    kb, _, pb = b.partition(":")
    if ka == kb and (not pa or not pb):
        return True
    return False


def _footprint_expected_categories(footprint: str) -> set[str]:
    """从封装族推断期望器件分类；只认强信号，泛用封装返回空集不判。

    - IND*：电感；CAP*：电容。

    刻意不再把 R0402/C0603 这类“R/C+尺寸码”当证据：嘉立创生态里有大量工程沿用
    R0402 命名放电容（实测 47 块样板里 1000+ 行），按封装名判类别会把正常板刷成
    上千条误报。真正的“位号与参数不符”由 ``designator_prefix_mismatch`` 抓，
    真正的“同料号跨尺寸”由 ``mpn_conflict`` 抓，各司其职。
    """
    family = _footprint_family(footprint)
    expected: set[str] = set()
    if family.startswith("ind"):
        expected.add("电感")
    elif family.startswith("cap"):
        expected.add("电容")
    return expected


def _keyword_category(comment: str, value: str, footprint: str = "") -> str:
    """按名称/参数/封装关键词推断分类；分类源与 model 保持一致，单一维护。

    子类（钽电容、MOSFET、TVS…）也由 `_category_by_text` 返回；前缀矛盾比对时
    再经 `base_category` 归一到父类，避免子类与前缀父类误报不符。
    """
    category = _category_by_text(comment, value, footprint)
    if category:
        return category
    # model 电阻靠阻值单位/封装码识别；备注只写“电阻”二字时在此兜底。
    if "电阻" in f"{comment} {value}".lower():
        return "电阻"
    return ""


# ---- 文档缺口规则的文本关键词（只在 BOM 文本可见范围内判定，不推断电路需求）----

# 有极性器件类别：普通二极管、TVS/ESD 保护管、发光二极管，以及有极性的铝电解/钽电容。
# 压敏电阻、薄膜电容、普通陶瓷(MLCC)电容、MOSFET/BJT、自恢复保险丝均无极性，不列在此处；
# 电解/钽电容在旧数据分类为空时，仍由下面的文本关键词兜底识别。
_POLARITY_CATEGORIES = {"二极管", "TVS/ESD 保护管", "发光二极管", "铝电解电容", "钽电容"}
_POLARITY_NOTE_KEYS = ("极性", "正极", "负极", "阳极", "阴极", "anode", "cathode", "polarity")
_ELECTROLYTIC_KEYS = ("电解", "钽", "铝电解", "tantalum", "electrolytic")

_TOLERANCE_RE = re.compile(r"%|精度|容差|tolerance|±")
_POWER_RE = re.compile(r"\d+(?:\.\d+)?\s*w\b|功率|1/4\s*w|1/8\s*w|1/16\s*w")
_VOLTAGE_RE = re.compile(r"\d+\s*v\b|耐压|voltage|\bwv\b")
# 纯字母 2~6 位、不含数字与分隔符，视为只写了系列名（如 RES / CAP / LED）。
_SERIES_ONLY_RE = re.compile(r"^[A-Za-z]{2,6}$")
# 替代料的批准/适用条件关键词；只填了替代料号而没有这些，提示补条件。
_ALT_CONDITION_KEYS = ("批准", "认可", "条件", "适用", "验证", "approved", "equiv", "equivalent", "限用")


_CONNECTOR_CATEGORIES = {"连接器", "连接器/排针", "连接器/接口"}
# 这些品类本来就不进商城采购单（铜点、铜柱、螺丝），不按“缺采购料号”报。
_NO_PURCHASE_CATEGORIES = {"测试点", "结构件"}
# 这些封装族虽可能在网络名/封装名里带 LED 字样（如 RJ45_LED、变压器、测试点），
# 但不是需要单独核对极性的独立器件。
_NON_POLARIZED_FOOTPRINT = ("test-point", "test point", "rj45", "tran", "header", "connector")


def _has_polarity_note(text: str) -> bool:
    blob = text.lower()
    return any(key in blob for key in _POLARITY_NOTE_KEYS)


def _is_polarized_device(item: BomItem) -> bool:
    """判断是否属有极性器件：二极管/LED，或文本标注为电解/钽电容。普通陶瓷电容不算。"""
    footprint = item.footprint.lower()
    if item.category in _CONNECTOR_CATEGORIES:
        return False
    if any(key in footprint for key in _NON_POLARIZED_FOOTPRINT):
        return False
    text = f"{item.comment} {item.value} {item.footprint}".lower()
    if item.category in _POLARITY_CATEGORIES:
        return True
    return any(key in text for key in _ELECTROLYTIC_KEYS)


def _is_jumper_or_short(item: BomItem) -> bool:
    """0Ω 跳线/短接片：没有阻值与极性可言，不按阻容参数缺失或极性器件提示。"""
    text = f"{item.comment} {item.value} {item.footprint}".lower()
    return ("short" in item.footprint.lower()
            or re.search(r"0\s*[ωΩr]\b|0r\b|短接|跳线|jumper", text) is not None)


def _missing_resistor_spec(text: str) -> bool:
    """电阻缺精度或功率关键词（两者有其一即视为参数基本可采购）。"""
    return not (_TOLERANCE_RE.search(text) or _POWER_RE.search(text))


def _missing_capacitor_spec(text: str) -> bool:
    """电容缺耐压关键词；介质类型作为提示项不强制，避免过度告警。"""
    return not _VOLTAGE_RE.search(text)


# 供应链类规则的级别，单独表出便于文档与注入器对齐
SUPPLY_RULE_LEVEL = {
    "part_not_found": "Warning",
    "part_lifecycle_risk": "Warning",
    "stock_insufficient": "Warning",
    "single_source": "Warning",
    "footprint_supplier_mismatch": "Warning",
    "moq_below": "Info",
    "price_missing": "Info",
    "rohs_risk": "Warning",
}


def _audit_supply(items: List[BomItem], provider: SupplierProvider) -> List[AuditIssue]:
    """供应链校验：仅在接入数据源后启用，逐料号核对可获得性、生命周期与合规。

    每条判定的前提是**接口真的给了该项数据**；接口不提供的字段留空即跳过，
    不做推测，避免把"未知"当成"有问题"。同一料号在多行出现时只查一次。
    """
    issues: List[AuditIssue] = []
    infos = fetch_infos(items, provider)
    if not infos:
        return issues

    for item in items:
        part = (item.supplier_pn or "").strip()
        if not part:
            continue
        # 查询本身失败（断网/超时/接口异常）的料号整条跳过：查不动不等于查无此料。
        info = infos.get(part.upper())
        if info is not None and info.raw.get(LOOKUP_ERROR_KEY):
            continue
        # part_not_found 只对“确实查过且查不到”的料号判定。
        refs = item.designators
        if info is None:
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["part_not_found"],
                rule="part_not_found",
                designators=refs,
                message=f"供应商料号 {part} 在{database_name(provider)}中未查到，可能料号写错、已下架或不在该库。",
                suggestion="核对供应商料号是否复制错误；确认该料号在目标商城仍可售，或改用可采购的替代料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
            continue

        if info.is_eol or info.is_nrnd:
            state = "已停产（EOL）" if info.is_eol else "不推荐用于新设计（NRND）"
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["part_lifecycle_risk"],
                rule="part_lifecycle_risk",
                designators=refs,
                message=f"供应商料号 {part} 状态为{state}，量产与后续维护有断料风险。",
                suggestion="尽早确认替代料或备货量；新品设计不要选用停产料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        need = item.quantity
        if info.stock is not None and need is not None and info.stock < need:
            extra = f"，交期约 {info.lead_time_days} 天" if info.lead_time_days else ""
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["stock_insufficient"],
                rule="stock_insufficient",
                designators=refs,
                message=f"供应商料号 {part} 当前库存 {info.stock}，本行需求 {need:g}，库存不足{extra}。",
                suggestion="提前下单订货或分批备料；关键物料建议保留安全库存。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if info.moq is not None and need is not None and need < info.moq:
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["moq_below"],
                rule="moq_below",
                designators=refs,
                message=f"供应商料号 {part} 最小起订量 {info.moq}，本行需求 {need:g}，需凑单或按整卷采购。",
                suggestion="确认是否接受按起订量采购；否则与同板其他料号合并下单或改用小包装规格。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if info.price is None:
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["price_missing"],
                rule="price_missing",
                designators=refs,
                message=f"供应商料号 {part} 未取得价格，成本核算不完整。",
                suggestion="补充价格或在采购前询价，避免投板后成本失控。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if info.alternatives == 0:
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["single_source"],
                rule="single_source",
                designators=refs,
                message=f"供应商料号 {part} 无可用替代料，属单一来源物料。",
                suggestion="评估是否需要第二来源；关键物料建议在设计中预留兼容封装。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if info.rohs is False:
            issues.append(AuditIssue(
                level=SUPPLY_RULE_LEVEL["rohs_risk"],
                rule="rohs_risk",
                designators=refs,
                message=f"供应商料号 {part} 标注为非 RoHS 合规，出口或认证场景存在风险。",
                suggestion="确认产品认证要求；需合规时改用 RoHS 版本料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        # 料号与封装交叉核对：两边封装都能识别且明显不兼容时才报。
        # 商城封装名（DO-214AA(SMB) / DFN1006-2L / SMD3215-2P）与 EDA 封装名
        # （SMB_L4.6-W3.6… / crystal-smd_l3.2-w1.5）写法差异极大，识别不了就跳过，
        # 避免把命名差异当成挂错封装。
        if info.package and item.footprint:
            verdict = _footprint_compatible(info.package, item.footprint)
            if verdict is False:
                issues.append(AuditIssue(
                    level=SUPPLY_RULE_LEVEL["footprint_supplier_mismatch"],
                    rule="footprint_supplier_mismatch",
                    designators=refs,
                    message=f"供应商料号 {part} 官方封装为 {info.package}，BOM 填的是 {item.footprint}，封装可能挂错。",
                    suggestion="在 EDA 中核对封装是否与料号匹配，避免贴片焊盘不匹配导致整板返工。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))
    return issues


def database_name(provider: SupplierProvider) -> str:
    """报告里描述数据来源；未接入时给出可读说法。"""
    return getattr(provider, "name", "器件库") or "器件库"


def audit_items(items: List[BomItem], provider: SupplierProvider | None = None,
                rule_pack: Any = "") -> List[AuditIssue]:
    """对 BOM 行执行规则审计，返回问题列表。

    ``provider`` 为供应链数据源；不传时只用离线规则，结果与接入前一致。
    ``rule_pack`` 可为内置规则包名或 JSON 路径（见 rulepack.py），默认不启用。
    """
    issues: List[AuditIssue] = []
    seen_designators: Dict[str, BomItem] = {}
    prefix_numbers: Dict[str, List[int]] = {}
    mpn_groups: Dict[str, List[BomItem]] = defaultdict(list)
    polarity_refs: List[str] = []
    polarity_row = 0
    polarity_source = ""

    for item in items:
        refs = item.designators
        is_dnp = item.assembly_status == "dnp"
        is_optional = item.assembly_status == "optional"

        if item.mpn and item.mpn.strip().upper() not in _NON_PART_MPN \
                and item.assembly_status not in {"dnp", "optional"}:
            mpn_groups[item.mpn.strip().upper()].append(item)

        if item.quantity is not None and item.quantity < 0:
            issues.append(AuditIssue(
                level="Error",
                rule="quantity_invalid",
                designators=refs,
                message=f"数量为负数：{item.quantity:g}，数量列填写非法。",
                suggestion="检查 BOM 数量列，确认器件用量；禁止贴装器件应标注 DNP/选装而不是填负数。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
        elif is_dnp or is_optional:
            # 已标注 DNP/选装：不论数量多少都记一条变体提示，采购与贴装按装配版本排除或选配；
            # 该行不参与数量与位号数一致性比对，也不报参数/极性缺失。
            state = "DNP（禁止贴装）" if is_dnp else "选装"
            issues.append(AuditIssue(
                level="Info",
                rule="dnp_marked",
                designators=refs,
                message=f"该行标记为{state}，采购与贴装时按装配变体排除或选配。",
                suggestion="确认所属装配版本；DNP 器件不计入本板用量，采购清单中相应排除。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
        elif item.quantity is not None and item.quantity == 0:
            issues.append(AuditIssue(
                level="Warning",
                rule="zero_qty_unmarked",
                designators=refs,
                message="数量为 0，但未标注 DNP 或选装状态，无法判断是漏贴、禁贴还是数量填错。",
                suggestion="核对该行是否应贴装；禁贴/选装请在装配状态或备注列明确标注 DNP/选装。",
                source_file=item.source_file,
                row_number=item.row_number,
                ))

        # 数量列填了内容但解析不出数字（区别于真正留空），避免被静默当成空数量。
        if item.quantity is None and item.quantity_raw:
            issues.append(AuditIssue(
                level="Warning",
                rule="quantity_unparseable",
                designators=refs,
                message=f"数量列填写为 `{item.quantity_raw}`，无法识别为数字。",
                suggestion="把数量改为纯数字（如 3），去掉文字或异常后缀后再导出 BOM。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.mpn and not item.supplier_pn and not item.value and not item.comment:
            issues.append(AuditIssue(
                level="Error",
                rule="missing_purchase_info",
                designators=refs,
                message="缺少料号、供应商料号和参数值，可能无法采购核对。",
                suggestion="补充制造商料号、供应商料号或清晰参数值。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if _is_placeholder(item.mpn) or _is_placeholder(item.comment) or _is_placeholder(item.value):
            issues.append(AuditIssue(
                level="Warning",
                rule="unresolved_placeholder",
                designators=refs,
                message="字段中仍带有未回填的模板占位标记，不能作为有效料号或参数。",
                suggestion="在 EDA 中回填真实制造商料号/参数后再导出 BOM。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        # 有制造商料号、缺供应商料号：采购能按料号找货，只是下单前多一步核编号。
        # 测试点/结构件本来就没有商城料号（铜点、铜柱、螺丝），不按采购缺项报。
        if (not item.mpn and not item.supplier_pn and (item.value or item.comment)
                and not is_dnp and item.category not in _NO_PURCHASE_CATEGORIES):
            issues.append(AuditIssue(
                level="Warning",
                rule="purchase_key_missing",
                designators=refs,
                message="既没有制造商料号也没有立创/供应商编号，采购只能按参数人工选型。",
                suggestion="补制造商完整料号或立创商城编号（C 开头），否则无法直接下单、也无法核对替代料。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
        elif not item.mpn and not is_dnp:
            issues.append(AuditIssue(
                level="Info",
                rule="missing_manufacturer_pn",
                designators=refs,
                message="缺少制造商料号；已有供应商编号可下单，但跨商城比价和替代料核对要人工补。",
                suggestion="补制造商料号，便于替代料和采购复核。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.supplier_pn and item.mpn:
            issues.append(AuditIssue(
                level="Info",
                rule="missing_supplier_pn",
                designators=refs,
                message="缺少供应商料号；采购下单前仍需核对商城编号。",
                suggestion="补充供应商料号或在采购清单中人工确认。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.footprint:
            issues.append(AuditIssue(
                level="Warning",
                rule="missing_footprint",
                designators=refs,
                message="缺少封装信息。",
                suggestion="补充封装，避免贴片焊接或装配核对出错。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.value and not item.comment:
            issues.append(AuditIssue(
                level="Warning",
                rule="missing_value",
                designators=refs,
                message="参数值为空。",
                suggestion="补充阻值、容值、型号或其他可识别参数。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        # 备注与参数值比对：先做文本粗比；电阻/电容若仅单位或写法不同（10k 与 10kΩ、
        # 100nF 与 0.1uF），归一为基数数值后等价则不报。备注包含型号（如 “SS34 注意负极”）
        # 属补充说明而非冲突，也不报。
        if (item.comment and item.value
                and not _looks_like_part_number(item.comment)):
            left = _normalize_value(item.comment)
            right = _normalize_value(item.value)
            contains = left in right or right in left
            if (left != right and not contains
                    and not _passive_equivalent(item.comment, item.value, item.category)):
                issues.append(AuditIssue(
                    level="Warning",
                    rule="comment_value_mismatch",
                    designators=refs,
                    message=f"备注/型号为 `{item.comment}`，参数值为 `{item.value}`，两者不一致。",
                    suggestion="确认哪一列是采购参数，避免电阻容值或型号填写错位。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))

        # 料号只写了纯字母系列名（如 RES/CAP/LED），缺完整订货号后缀，采购无法唯一识别。
        if item.mpn and item.mpn.strip().upper() not in _NON_PART_MPN \
                and _SERIES_ONLY_RE.match(item.mpn.strip()):
            issues.append(AuditIssue(
                level="Warning",
                rule="mpn_series_only",
                designators=refs,
                message=f"制造商料号 `{item.mpn}` 像器件系列名，没有完整订货号后缀。",
                suggestion="补全制造商完整订货号（含阻值/容值/精度/封装等后缀），避免按系列名错采相近型号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        # 替代料已列出，但备注/替代料列里没有批准或适用条件说明；不能仅凭封装相同视为等效。
        if item.alternative:
            alt_text = f"{item.comment} {item.alternative}".lower()
            if not any(key in alt_text for key in _ALT_CONDITION_KEYS):
                issues.append(AuditIssue(
                    level="Warning",
                    rule="alternative_missing_condition",
                    designators=refs,
                    message=f"列出了替代料 `{item.alternative}`，但缺少批准状态或适用条件说明。",
                    suggestion="记录替代料的批准人、适用版本与参数差异；电源/时钟/射频/精密器件替代前需工程确认。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))

        # 无制造商料号、只能靠描述采购的阻容，检查描述里是否带关键参数关键词。
        # 有完整料号的行参数由料号承载，不强制描述补全，避免在真实 BOM 上刷屏。
        # DNP/选装行与 0Ω 跳线短接片不参与参数完整性检查。
        desc_text = f"{item.comment} {item.value}".lower()
        skip_spec = is_dnp or is_optional or _is_jumper_or_short(item)
        if not skip_spec and not item.mpn and item.category == "电阻" and _missing_resistor_spec(desc_text):
            issues.append(AuditIssue(
                level="Info",
                rule="param_spec_missing",
                designators=refs,
                message="电阻描述未见精度或功率参数，仅凭阻值难以唯一采购。",
                suggestion="补充精度（如 1%/5%）与功率（如 1/4W），或直接补制造商完整料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
        if not skip_spec and not item.mpn and item.category in CAPACITOR_CATEGORIES and _missing_capacitor_spec(desc_text):
            issues.append(AuditIssue(
                level="Info",
                rule="param_spec_missing",
                designators=refs,
                message="电容描述未见耐压参数，仅凭容值难以唯一采购。",
                suggestion="补充额定电压（如 25V/50V）与介质类型，或直接补制造商完整料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
        # 继电器/蜂鸣器：线圈电压、额定电压决定能不能直接替换，是这两个品类的首要参数。
        if (not skip_spec and not item.mpn and item.category == "继电器"
                and not _VOLTAGE_RE.search(desc_text)):
            issues.append(AuditIssue(
                level="Info",
                rule="param_spec_missing",
                designators=refs,
                message="继电器描述未见线圈电压（如 5V/12V），无法确定驱动电路是否匹配。",
                suggestion="补充线圈电压、触点形式（常开/常闭）与触点容量，或补完整料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))
        if (not skip_spec and not item.mpn and item.category == "蜂鸣器"
                and not _VOLTAGE_RE.search(desc_text)):
            issues.append(AuditIssue(
                level="Info",
                rule="param_spec_missing",
                designators=refs,
                message="蜂鸣器描述未见额定电压，无法确定是有源/无源及驱动方式。",
                suggestion="补充额定电压、有源/无源与尺寸，或补完整料号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        # 有极性器件（二极管/LED/电解钽电容）未注明方向：按板汇总成一条。
        # 单颗二极管不写“阴极朝哪”是行业常态，逐行提示会把 100+ 条有效信息淹掉；
        # 汇总后仍然是可执行的核对清单（列出全部位号），信息量不减、噪声大降。
        if (not is_dnp and _is_polarized_device(item) and not _has_polarity_note(
                f"{item.comment} {item.value} {item.footprint}")):
            for ref in refs or [""]:
                if ref not in polarity_refs:
                    polarity_refs.append(ref)
            if not polarity_row:
                polarity_row = item.row_number
                polarity_source = item.source_file

        expected_categories = _footprint_expected_categories(item.footprint)
        # 子类先归一到父类再比封装族：如钽电容挂 C0603 封装，仍属电容族，不误报挂反。
        item_base = base_category(item.category)
        if expected_categories and item.category and item_base not in expected_categories:
            issues.append(AuditIssue(
                level="Warning",
                rule="footprint_category_mismatch",
                designators=refs,
                message=f"封装 {item.footprint} 属「{'/'.join(sorted(expected_categories))}」封装族，"
                        f"但器件分类为「{item.category}」，类别与封装可能挂反。",
                suggestion="核对位号前缀、参数值与封装：确认是封装选错，还是分类/参数填错位号。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if not item.category:
            issues.append(AuditIssue(
                level="Info",
                rule="missing_category",
                designators=refs,
                message="未识别到器件分类。",
                suggestion="可补充分类，便于多板汇总统计。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        # DNP/选装器件不计入本板用量，数量与位号数不做一致性比对。
        if (not is_dnp and not is_optional and item.quantity is not None and refs
                and float(item.quantity).is_integer()
                and int(item.quantity) != len(refs)):
            issues.append(AuditIssue(
                level="Warning",
                rule="quantity_ref_mismatch",
                designators=list(refs),
                message=f"数量 {int(item.quantity)} 与位号个数 {len(refs)} 不一致。",
                suggestion="核对采购数量与位号清单：补齐遗漏位号或修正数量；多位号物料的数量应等于位号数。",
                source_file=item.source_file,
                row_number=item.row_number,
            ))

        if refs:
            prefix_cat = _prefix_category(refs[0])
            keyword_cat = _keyword_category(item.comment, item.value, item.footprint)
            # X 前缀在国产图纸里既可能是晶振也可能是 FPC/排线座；此时类别指向连接器
            # 就不算冲突，避免把 FPC 座全刷成“位号前缀与类别不符”。
            x_as_connector = prefix_cat == "晶振" and base_category(keyword_cat) == "连接器"
            # 前缀只到父类，关键词可能返回子类；两边都归一到父类再比较，避免同族误报。
            if (prefix_cat and keyword_cat and not x_as_connector
                    and base_category(prefix_cat) != base_category(keyword_cat)):
                issues.append(AuditIssue(
                    level="Info",
                    rule="designator_prefix_mismatch",
                    designators=list(refs),
                    message=f"位号前缀归入「{prefix_cat}」，但参数/名称指向「{keyword_cat}」。",
                    suggestion="核对器件类别与位号前缀是否用错（例如电感误用 U 前缀），必要时在 EDA 中改位号。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))

        for designator in refs:
            if designator and (designator.isdigit() or re.search(r"[^A-Za-z0-9_]", designator)):
                issues.append(AuditIssue(
                    level="Warning",
                    rule="invalid_designator",
                    designators=[designator],
                    message=f"位号 `{designator}` 格式不规范（应为字母前缀加数字，如 R1；允许下划线接口标识）。",
                    suggestion="按位号规范重命名器件，避免导出后无法与位号清单匹配。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))

        for designator in refs:
            if designator in seen_designators:
                previous = seen_designators[designator]
                issues.append(AuditIssue(
                    level="Error",
                    rule="duplicate_designator",
                    designators=[designator],
                    message=f"位号 {designator} 重复出现（两行都用它）。",
                    suggestion="单板内重复会重复投料，必须改位号；若这份 BOM 是多个 PCB 合并导出的，"
                               "请按板分开审计——不同板的 R1 本来就会重名。",
                    source_file=item.source_file,
                    row_number=item.row_number,
                ))
            else:
                seen_designators[designator] = item

            parsed = _designator_prefix(designator)
            if parsed:
                prefix, number = parsed
                prefix_numbers.setdefault(prefix, []).append(number)

    # 有极性器件汇总（每个位号只列一次）：贴装前按封装丝印与装配图核对方向。
    if polarity_refs:
        issues.append(AuditIssue(
            level="Info",
            rule="polarity_note_missing",
            designators=list(polarity_refs),
            message=f"本板 {len(polarity_refs)} 个有极性器件未在 BOM 注明方向（二极管/LED/电解钽电容）。",
            suggestion="贴装前按封装丝印、Pin 1 与装配图核对方向；需交接给贴片厂时在备注补极性要求。",
            source_file=polarity_source,
            row_number=polarity_row,
        ))

    for prefix, numbers in prefix_numbers.items():
        if len(numbers) < 3:
            continue
        missing = sorted(set(range(min(numbers), max(numbers) + 1)) - set(numbers))
        if missing:
            missing_refs = [f"{prefix}{n}" for n in missing]
            issues.append(AuditIssue(
                level="Info",
                rule="designator_gap",
                designators=missing_refs,
                message=f"{prefix} 系列位号存在跳号：{', '.join(missing_refs)}。",
                suggestion="多为删件后未重排位号；确认没有整行漏料即可。",
            ))

    for mpn, group in mpn_groups.items():
        if len(group) < 2:
            continue
        designators = sorted({d for g in group for d in g.designators})
        # 判“能不能合并”看三件事：料号相同、参数文本相同、封装尺寸相同。
        # 库命名差异（C0603 与 R0603）尺寸一致、焊盘一致，按可合并处理，不报冲突。
        sizes = {_footprint_size(g.footprint) or _footprint_family(g.footprint) for g in group}
        # 只用“真的写了参数”的行比参数：有些行把料号写在备注列、参数列留空，
        # 空值不能当成“参数不同”，否则同料号会被误报成冲突。
        values = {_value_key(g) for g in group if g.value}
        if len(sizes) == 1 and len(values) <= 1:
            issues.append(AuditIssue(
                level="Info",
                rule="duplicate_part_row",
                designators=designators,
                message=f"料号 {mpn} 拆成 {len(group)} 行，参数与封装尺寸相同，可合并。",
                suggestion="将相同料号、参数、封装的多行位号合并到一行，便于多板汇总与采购。",
                source_file=group[0].source_file,
                row_number=group[0].row_number,
            ))
        else:
            issues.append(AuditIssue(
                level="Warning",
                rule="mpn_conflict",
                designators=designators,
                message=f"料号 {mpn} 出现在参数或封装不同的多行中，存在料号/参数冲突。",
                suggestion="逐行核对该料号对应的参数与封装，排除料号填错或重复挂料。",
                source_file=group[0].source_file,
                row_number=group[0].row_number,
            ))

    # 供应链校验仅在接入数据源时追加，未接入时这一步不产生任何结果。
    if provider is not None and getattr(provider, "enabled", False):
        issues.extend(_audit_supply(items, provider))

    # 可选规则包：默认不启用，启用后只追加 pack:* 规则，不改动上面 25 条离线结论。
    if rule_pack:
        from .rulepack import audit_with_pack

        issues.extend(audit_with_pack(items, rule_pack))

    issues.sort(key=lambda issue: ({"Error": 0, "Warning": 1, "Info": 2}.get(issue.level, 3), issue.rule))
    return issues


def summarize_issues(issues: List[AuditIssue]) -> Dict[str, int]:
    return {
        "Error": sum(i.level == "Error" for i in issues),
        "Warning": sum(i.level == "Warning" for i in issues),
        "Info": sum(i.level == "Info" for i in issues),
    }


@dataclass
class IssueGroup:
    """同一规则命中的多条问题聚合后的展示单元。"""

    rule: str
    level: str
    count: int
    designators: List[str]
    messages: List[str]
    suggestion: str
    row_numbers: List[int]


def _natural_ref_key(ref: str) -> Tuple[str, int, str]:
    """位号自然排序键：按字母前缀、数字数值、余下后缀排序，避免 R11 排在 R2 前。"""
    match = re.match(r"^([A-Za-z]+)(\d+)(.*)$", ref)
    if match:
        return match.group(1).upper(), int(match.group(2)), match.group(3)
    return ref.upper(), 0, ""


def group_issues(issues: List[AuditIssue]) -> List[IssueGroup]:
    """按规则分组聚合问题：位号、行号去重汇总，消息去重保留代表项，顺序沿用级别/规则排序。"""
    groups: List[IssueGroup] = []
    index: Dict[str, IssueGroup] = {}
    for issue in issues:
        group = index.get(issue.rule)
        if group is None:
            group = IssueGroup(
                rule=issue.rule,
                level=issue.level,
                count=0,
                designators=[],
                messages=[],
                suggestion=issue.suggestion,
                row_numbers=[],
            )
            index[issue.rule] = group
            groups.append(group)
        group.count += 1
        for ref in issue.designators:
            if ref not in group.designators:
                group.designators.append(ref)
        if issue.message not in group.messages:
            group.messages.append(issue.message)
        if issue.row_number and issue.row_number not in group.row_numbers:
            group.row_numbers.append(issue.row_number)

    for group in groups:
        group.designators.sort(key=_natural_ref_key)
        group.row_numbers.sort()
    return groups

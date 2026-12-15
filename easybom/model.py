"""BOM 数据模型与字段归一。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def _clean_text(value: Any) -> str:
    """去掉空白、零宽字符和常见空值标记。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.lower() in {"-", "--", "—", "n/a", "na", "none", "null", "nil",
                         "tbd", "unknown", "/", "...", "…", "待定", "待确定",
                         "?", "？", "??", "？？"}:
        return ""
    return text


def split_designators(value: Any) -> List[str]:
    """把位号字符串拆成列表，兼容逗号、分号、空格和斜杠分隔。"""
    return parse_designators(value)[0]


# 位号列里混进来的状态标记：EDA 导出常把“不贴”写成 NC/NF/DNP 贴在位号列。
_REF_STATUS_MARKERS = {
    "nc", "n/c", "n.c.", "n c", "dnp", "nf", "nofit", "no fit", "do not fit",
    "不贴", "不贴装", "禁贴", "勿贴", "选装", "optional",
}
_REF_WITH_STATUS_RE = re.compile(
    r"^([A-Za-z]+\d+)\s*[\(（\[]\s*(nc|n/c|n\.c\.|dnp|nf|不贴|不贴装|禁贴|选装|optional)\s*[\)）\]]$",
    re.IGNORECASE,
)


def parse_designators(value: Any) -> tuple[List[str], str]:
    """拆位号并识别夹带的装配状态，返回 ``(位号列表, 状态)``。

    EDA 导出里同一列常见三种写法：``R1,R2``、``U4(NC)``、以及整行只写 ``NC``。
    前两种要保住位号，第三种只表达“不贴”。位号去重保序——同一行重复写同一位号
    是导出瑕疵，不该被当成“位号重复”报错。
    """
    text = _clean_text(value)
    if not text:
        return [], ""
    text = (text.replace("，", ",").replace("；", ",").replace("、", ",")
                .replace("（", "(").replace("）", ")"))
    for sep in [";", "/", " ", "\t", "\n", ","]:
        text = text.replace(sep, ",")

    refs: List[str] = []
    status = ""
    saw_status_marker = False
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        low = token.lower()
        if low in _REF_STATUS_MARKERS:
            status = "optional" if low in {"选装", "optional"} else "dnp"
            saw_status_marker = True
            continue
        # “NC1”这类带号标记是导出时的“未连接”占位，不是真实位号：
        # 丢掉它但**不**把整行判成不贴（同一行还有 R1/R2 要贴）。
        if re.fullmatch(r"nc\d*", low):
            saw_status_marker = True
            continue
        matched = _REF_WITH_STATUS_RE.match(token)
        if matched:
            token = matched.group(1)
            status = "optional" if matched.group(2).lower() in {"选装", "optional"} else "dnp"
            saw_status_marker = True
        if token not in refs:
            refs.append(token)
    if not refs and saw_status_marker:
        status = status or "dnp"
    return refs, status


def parse_quantity(value: Any) -> Optional[float]:
    """解析数量；无法识别时返回 None。"""
    text = _clean_text(value)
    if not text:
        return None
    text = text.replace("pcs", "").replace("PCS", "").strip()
    try:
        return float(text)
    except ValueError:
        return None


# 装配状态关键字：DNP（禁止贴装）与选装分别归集；备注列里写这些词也视为状态标记。
_DNP_KEYS = (
    "dnp", "do not populate", "do not mount", "do not fit", "do not assemble",
    "不贴装", "禁贴", "不贴", "不装", "不焊接", "勿贴", "禁止贴装", "不贴件",
)
_OPTIONAL_KEYS = ("选装", "可选", "选配", "可选贴装", "optional", "selective")


def parse_assembly_status(*texts: Any) -> str:
    """从装配状态列或备注文本识别装配状态。

    返回 ``dnp``（禁止贴装/不连接）、``optional``（选装）或空串（正常贴装/未注明）。
    EDA 常把 DNP 写在备注而不是独立列，所以状态列与备注一起参与识别；
    只做文本关键字匹配，不推断电路上是否真的该贴。
    """
    parts = [_clean_text(t).lower() for t in texts if t]
    # 精确标记：NC（Not Connected / 不贴装）单独成行时按禁贴处理，
    # 不能用子串匹配，避免料号或网络名里带 “nc” 被误判。
    if any(part in {"nc", "n.c.", "n c", "dnc"} for part in parts):
        return "dnp"
    blob = " ".join(parts)
    if any(key in blob for key in _DNP_KEYS):
        return "dnp"
    if any(key in blob for key in _OPTIONAL_KEYS):
        return "optional"
    return ""


PREFIX_CATEGORY = {
    "R": "电阻",
    "C": "电容",
    "L": "电感",
    "D": "二极管",
    "Q": "三极管",
    "U": "集成电路/模块",
    "LED": "发光二极管",
    "SW": "按键/开关",
    "S": "按键/开关",
    "H": "连接器/排针",
    "J": "连接器",
    "X": "晶振",
    "Y": "晶振",
    "P": "电源接口",
    "F": "保险丝",
    "K": "继电器",
    "BUZZER": "蜂鸣器",
}

# 额外整段位号前缀：常见接口、分立结构件与功能模组。
EXTRA_PREFIX_CATEGORY = {
    "TP": "测试点",
    "CS": "测试点",
    "FB": "磁珠",
    "BAT": "电池",
    "BT": "电池",
    "MIC": "麦克风",
    "CN": "连接器/排针",
    "FPC": "连接器/排针",
    "USB": "连接器/接口",
    "HDMI": "连接器/接口",
    "RJ": "连接器/接口",
    "CARD": "连接器/接口",
    "RF": "连接器/接口",
    "AUDIO": "连接器/接口",
    "SCREW": "结构件",
    "CPU": "集成电路/模块",
    "PCH": "集成电路/模块",
    "DIMM": "连接器/接口",
    "SU": "集成电路/模块",
    "ANT": "天线",
    "SATA": "连接器/接口",
    "PCIEX": "连接器/接口",
    "PEX": "连接器/接口",
    "SSD": "连接器/接口",
    # 电源/音频/机电件常用位号：LDO 是稳压器、BZ/LS 是发声件、T 是变压器、
    # VR/RP 是电位器。这些位号前缀在国产板厂图纸里很常见，不登记会落到“未分类”。
    "LDO": "集成电路/模块",
    "BUZ": "蜂鸣器",
    "BZ": "蜂鸣器",
    "LS": "喇叭",
    "SPK": "喇叭",
    "T": "变压器",
    "VR": "电位器",
    "RP": "电位器",
    "POT": "电位器",
}

# ---- 器件分类家族：子类归并到同一父类，规则按家族集合包含判断 ----
# 位号前缀（R/C/D/Q/F）只能定位到父类；子类（钽电容、MOSFET、TVS…）由备注/参数/
# 封装文本关键词识别。规则里凡是“电容族/二极管族…”的判断都用下面的集合包含，
# 不要只匹配单个父类名，否则细分后的子类会漏判。
CAPACITOR_CATEGORIES = {"电容", "铝电解电容", "钽电容", "薄膜电容"}
DIODE_CATEGORIES = {"二极管", "TVS/ESD 保护管", "压敏电阻"}
TRANSISTOR_CATEGORIES = {"三极管", "MOSFET 场效应管", "IGBT/可控硅"}
FUSE_CATEGORIES = {"保险丝", "自恢复保险丝"}

# 子类 -> 父类名：位号前缀与关键词做家族级比对时，先把两边归一到父类再比较。
CATEGORY_BASE = {
    "铝电解电容": "电容",
    "钽电容": "电容",
    "薄膜电容": "电容",
    "TVS/ESD 保护管": "二极管",
    "压敏电阻": "二极管",
    "MOSFET 场效应管": "三极管",
    "IGBT/可控硅": "三极管",
    "自恢复保险丝": "保险丝",
    # 连接器三个细分名只是描述差异（排针/接口/电源座），比对位号前缀时同属一族，
    # 否则 USB1 挂排针会被报成“前缀与类别不符”，纯属噪声。
    "连接器/排针": "连接器",
    "连接器/接口": "连接器",
    "电源接口": "连接器",
}


def base_category(category: str) -> str:
    """把子类归一到父类名；已是父类或空串时原样返回。"""
    return CATEGORY_BASE.get(category, category)


# 位号带板号前缀时（如 YR82、BYC4、AFB8），取末尾核心字母归类。
CORE_PREFIX_CATEGORY = {
    "R": "电阻",
    "C": "电容",
    "L": "电感",
    "D": "二极管",
    "Q": "三极管",
    "U": "集成电路/模块",
    "X": "晶振",
    "Y": "晶振",
    "J": "连接器",
    "H": "连接器/排针",
    "K": "继电器",
    "F": "保险丝",
}


def _prefix_token(designator: str) -> str:
    """取位号开头的字母段（大写），无字母前缀时返回空串。"""
    match = re.match(r"^([A-Za-z]+)", designator)
    return match.group(1).upper() if match else ""


def _category_by_text(comment: str, value: str, footprint: str) -> str:
    """按备注/参数/封装文本关键词推断分类；推断不出返回空串。"""
    text = f"{comment} {value} {footprint}".lower()
    # 先剔除频率单位 MHz/kHz/GHz，避免其中的 mH 被误判为电感。
    text_no_freq = re.sub(r"\d\s*(m|k|g)\s*hz", " ", text)

    if "buzzer" in text or "蜂鸣" in text or "buz-" in text or "buzsmd" in text:
        return "蜂鸣器"
    # 电机：M 前缀本身有歧义（模块也用 M），只按“电机/motor”文字判定，不靠前缀猜。
    if "电机" in text or "马达" in text or re.search(r"\bmotor\b", text):
        return "电机"
    if "电位器" in text or "potentiometer" in text or "可调电阻" in text:
        return "电位器"
    if "变压器" in text or "transformer" in text:
        return "变压器"
    if "ferrite" in text or "bead" in text or "磁珠" in text or re.search(r"^fb\d", footprint.lower()):
        return "磁珠"
    # 注意："OLED" 里含有 "led" 子串，直接 in 判断会把 OLED 屏误判成发光二极管；
    # 这里用 (?<!o) 排除紧跟在字母 o 后面的 led，只匹配真正的 LED 字样。
    if re.search(r"(?<!o)led", text) or "发光" in text:
        return "发光二极管"
    # OLED/液晶/数码管属于显示模组，按模块归类，避免落到空分类。
    if "oled" in text or "lcd" in text or "显示屏" in text or "数码管" in text:
        return "集成电路/模块"
    # “开关”两字太泛：开关电源芯片、模拟开关、配电开关都是 IC，不是按键。
    # 先排除这些复合词，只把真正的机械开关归到按键/开关。
    _SWITCH_FALSE_FRIENDS = ("开关电源", "开关芯片", "开关控制器", "模拟开关", "开关稳压",
                             "开关管", "配电开关", "升降压", "限流开关")
    if re.search(r"按键|轻触|拨动|船型|微动|拨码|tactile|tact switch|dip switch", text) \
            or ("开关" in text and not any(k in text for k in _SWITCH_FALSE_FRIENDS)) \
            or ("switch" in text and "g-switch" not in text and "switching" not in text):
        return "按键/开关"
    # 保护件优先于普通电阻/二极管：压敏电阻是无极性保护器件，不能被阻值正则归成电阻。
    if "varistor" in text or "压敏" in text or re.search(r"\bmov\b", text):
        return "压敏电阻"
    # TVS/ESD 是瞬态抑制保护二极管；料号系列（SMBJ/SMCJ/P6KE 等）也按保护管归类。
    if "tvs" in text or "esd" in text or "静电" in text or "瞬态抑制" in text \
            or re.search(r"\b(smbj|smcj|p6ke|spg)\d", text):
        return "TVS/ESD 保护管"

    # 阻值/容值/感值单位是比“封装码命名”更硬的证据：嘉立创库里有大量电容沿用
    # R0402 这种电阻命名，若先按封装码判类别，会把 680pF 判成电阻，还会连带
    # 把位号前缀规则刷成误报。所以先看单位，封装码只作兜底。
    # 注意：text 已做过 lower()，大写 Ω(U+03A9) 会被转成小写 ω，两类字符都要兼容。
    if re.search(r"\d\s*(k|m|u|µ)?\s*[Ωω]", text_no_freq) or "ohm" in text_no_freq:
        return "电阻"

    # 电容介质关键词本身就是强信号（即使参数写成三位数码法 106 也认得出）。
    if "钽" in text or "tantalum" in text:
        return "钽电容"
    if "电解" in text or "electrolytic" in text or "铝电解" in text:
        return "铝电解电容"
    if "cbb" in text or "薄膜" in text or "film capacitor" in text \
            or "聚丙烯" in text or "polypropylene" in text:
        return "薄膜电容"

    # 电容介质细分：先判有极性/特殊介质，最后才落到普通（陶瓷 MLCC）电容。
    # 钽电容、铝电解有极性；薄膜(CBB)与普通 MLCC 无极性，极性规则据此区分。
    if re.search(r"\d\s*(u|µ|n|p)\s*f", text_no_freq):
        if "钽" in text or "tantalum" in text:
            return "钽电容"
        if "电解" in text or "electrolytic" in text or "铝电解" in text:
            return "铝电解电容"
        if "cbb" in text or "薄膜" in text or "film capacitor" in text \
                or "聚丙烯" in text or "polypropylene" in text:
            return "薄膜电容"
        return "电容"

    if re.search(r"\d\s*(u|µ|n|m)\s*h", text_no_freq):
        return "电感"

    # 无单位或单位写法不规范时，退回封装码：R/C/L + 四位尺寸码。
    if re.search(r"^r0?\d{3}", footprint.lower()):
        return "电阻"
    if re.search(r"^c0?\d{3}", footprint.lower()):
        return "电容"
    if re.search(r"^l\d{3}", footprint.lower()):
        return "电感"

    # 描述里明确写了“芯片/控制器/稳压/驱动”等，先归集成电路：
    # 否则“USB 限流开关芯片”会被 usb 关键词归成连接器，反过来报位号不符。
    # 放在阻容感判定之后，避免“LED 驱动电阻”这类描述被误归成 IC。
    if re.search(r"芯片|集成电路|控制器|稳压|运放|放大器|驱动器|转换器|收发器|"
                 r"\bmcu\b|\bldo\b|\bdcdc\b|\bic\b", text):
        return "集成电路/模块"

    # 普通二极管（整流/开关/肖特基）；TVS/压敏已在上面优先判走。
    # 封装只认 SOD-123/SOD323 这类“SOD+数字”的二极管封装；SODIMM 是内存插槽，
    # 早期用 ^sod 会把 SODIMM260 判成二极管，进而误报“极性未注明”。
    if "diode" in text or "二极管" in text or "肖特基" in text or "schottky" in text \
            or "整流" in text or "rectifier" in text or re.search(r"^sod[-_]?\d{2,3}", footprint.lower()):
        return "二极管"

    # 三极管族：先功率器件/场效应，最后回退普通双极型 BJT。
    if "igbt" in text or "可控硅" in text or "晶闸管" in text or "triac" in text \
            or re.search(r"\bscr\b", text):
        return "IGBT/可控硅"
    if "mosfet" in text or "场效应" in text or "mos 管" in text \
            or re.search(r"[np]-mos", text) or "沟道" in text:
        return "MOSFET 场效应管"
    if "transistor" in text or "三极管" in text or "双极" in text \
            or "npn" in text or "pnp" in text or "bjt" in text:
        return "三极管"

    # 保险丝族：自恢复(PPTC/PTC)与一次性(Fuse)区分，二者保护特性不同。
    if "pptc" in text or "自恢复" in text or "自复" in text or "resettable" in text \
            or "polyswitch" in text or "polyfuse" in text:
        return "自恢复保险丝"
    if "fuse" in text or "保险丝" in text or "熔断器" in text:
        return "保险丝"
    # 频率数值只在未被剔除频率单位的文本上匹配，避免蜂鸣器等带标称频率的器件被误判为晶振。
    if "xtal" in text or "晶振" in text or "晶体" in text \
            or re.search(r"\d\s*(k|m)\s*hz", text_no_freq):
        return "晶振"
    if "test-point" in text or "test point" in text or "测试点" in text:
        return "测试点"
    if "antenna" in text or "天线" in text or re.search(r"^ant", footprint.lower()):
        return "天线"
    if any(k in text for k in ["connector", "fpc", "usb", "hdmi", "rj45", "tf-", "ipex",
                                "audio", "pci", "pcie", "3gio", "header", "排针", "座",
                                "接口", "conn", "ddr", "sata", "ngff", "m.2", "ssd",
                                "pin2", "pin 2"]):
        return "连接器/排针"
    if re.search(r"\bbat\b", text) or "电池" in text:
        return "电池"
    if "mic" in text or "麦克风" in text or "话筒" in text:
        return "麦克风"
    # "m3" 是螺丝规格，需按词边界匹配，避免命中 STM32 这类芯片型号里的 m3 子串。
    if any(k in text for k in ["螺丝", "螺钉", "螺母", "铜柱", "支架", "mech"]) \
            or re.search(r"\bm3\b", text):
        return "结构件"
    return ""


def infer_category(designators: List[str], comment: str = "", value: str = "", footprint: str = "") -> str:
    """根据文本关键词和位号前缀推断器件分类；推断不出时返回空字符串。"""
    # 文本关键词优先：位号可能带板号前缀，而备注/封装信息更直接。
    text_category = _category_by_text(comment, value, footprint)
    if text_category:
        return text_category

    for designator in designators:
        token = _prefix_token(designator)
        if not token:
            continue
        # 先整段匹配额外前缀与基础前缀。
        if token in EXTRA_PREFIX_CATEGORY:
            return EXTRA_PREFIX_CATEGORY[token]
        if token.startswith("DIMM"):
            return "连接器/接口"
        if token in PREFIX_CATEGORY:
            return PREFIX_CATEGORY[token]
        # J/H 开头的位号（如 JCOM1、JFP1）按连接器处理，容忍后续字母后缀。
        if token[0] == "J":
            return "连接器"
        if token[0] == "H":
            return "连接器/排针"
        # 退一步取末尾核心字母，兼容 YR82 / BYC4 / AFB8 这类板号前缀。
        if token[-1] in CORE_PREFIX_CATEGORY:
            return CORE_PREFIX_CATEGORY[token[-1]]
        if len(token) >= 2 and token[-2:] in CORE_PREFIX_CATEGORY:
            return CORE_PREFIX_CATEGORY[token[-2:]]
    return ""


@dataclass
class BomItem:
    """一行 BOM 物料。"""

    designators: List[str] = field(default_factory=list)
    comment: str = ""
    value: str = ""
    footprint: str = ""
    manufacturer: str = ""
    mpn: str = ""
    supplier_pn: str = ""
    quantity: Optional[float] = None
    quantity_raw: str = ""
    category: str = ""
    unit_price: Optional[float] = None
    assembly_status: str = ""
    alternative: str = ""
    source_file: str = ""
    row_number: int = 0
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def designator_text(self) -> str:
        return ", ".join(self.designators)

    @property
    def line_key(self) -> str:
        """用于对比的保守主键：料号优先，其次值+封装。"""
        if self.mpn:
            return f"mpn:{self.mpn.lower()}"
        return f"desc:{self.value.lower()}|{self.footprint.lower()}"

    def normalized_copy(self) -> "BomItem":
        return BomItem(
            designators=list(self.designators),
            comment=self.comment,
            value=self.value,
            footprint=self.footprint,
            manufacturer=self.manufacturer,
            mpn=self.mpn,
            supplier_pn=self.supplier_pn,
            quantity=self.quantity,
            quantity_raw=self.quantity_raw,
            category=self.category,
            unit_price=self.unit_price,
            assembly_status=self.assembly_status,
            alternative=self.alternative,
            source_file=self.source_file,
            row_number=self.row_number,
            raw=dict(self.raw),
        )

"""供应链数据接入层：预留商城接口位置，默认不联网。

设计原则：
- **默认零影响**：未配置数据源时使用 :class:`NullProvider`，审计结果与纯离线规则完全一致，
  不产生任何联网行为、不新增任何问题项；
- **接口先定好**：接入嘉立创商城（或任何器件库）时，只需实现 :class:`SupplierProvider`
  的 ``lookup()``，把返回值填进 :class:`PartInfo`，供应链相关规则立刻生效，无需改规则代码；
- **可离线复现**：:class:`CatalogProvider` 读本地 JSON 目录文件，格式与真实接口返回一致，
  评委无需任何账号即可复现供应链校验的完整链路；
- **可接真实商城**：:class:`easybom.lcsc.LcscProvider` 实时查立创商城（``--lcsc`` 开关），
  不需要登录或 API Key，结果缓存到本机；
- 数据只用于判定，不写入 BOM、不回写 EDA 工程、不落在报告里除结论外的敏感字段。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol

# 生命周期状态归一：商城接口各家用词不同，这里统一成三档
LIFECYCLE_EOL = {"eol", "obsolete", "discontinued", "停产", "已停产"}
LIFECYCLE_NRND = {"nrnd", "not recommended for new designs", "不推荐用于新设计"}


# 查询失败占位标记：网络超时/接口异常时用带此标记的 PartInfo 占位，
# 规则层看到它就跳过该料号——查不动 ≠ 查无此料，不能误报成 part_not_found。
LOOKUP_ERROR_KEY = "_lookup_error"


@dataclass
class PartInfo:
    """一个料号的供应链属性；未知字段留 None 表示该家接口不提供，规则不据此判定。"""

    part_number: str
    stock: Optional[int] = None
    lifecycle: str = ""
    price: Optional[float] = None
    moq: Optional[int] = None
    lead_time_days: Optional[int] = None
    rohs: Optional[bool] = None
    alternatives: Optional[int] = None
    package: str = ""
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_eol(self) -> bool:
        return self.lifecycle.strip().lower() in LIFECYCLE_EOL

    @property
    def is_nrnd(self) -> bool:
        return self.lifecycle.strip().lower() in LIFECYCLE_NRND


class SupplierProvider(Protocol):
    """商城/器件库接入协议。

    接入真实接口时新增一个类实现这两个成员即可，规则层无需改动：

    .. code-block:: python

        class JlcApiProvider:
            name = "嘉立创商城"
            enabled = True

            def lookup(self, part_number: str) -> Optional[PartInfo]:
                # 调官方接口，把返回字段映射进 PartInfo
                ...

            def close(self) -> None:
                ...
    """

    name: str
    enabled: bool

    def lookup(self, part_number: str) -> Optional[PartInfo]:
        """查一个料号；查不到返回 None，接口不提供某字段就把它留 None。"""

    def close(self) -> None:  # pragma: no cover - 空实现
        """释放连接；无状态实现留空即可。"""


class NullProvider:
    """默认实现：不联网、不查询，保证离线审计结果与接入前完全一致。"""

    name = "未接入"
    enabled = False

    def lookup(self, part_number: str) -> Optional[PartInfo]:  # noqa: ARG002 - 接口占位
        return None

    def close(self) -> None:
        return None

    def status_line(self, total_parts: int) -> str:
        return f"供应链校验：未启用（未接入商城接口，{total_parts} 个料号未做在线核对）"


class CatalogProvider:
    """本地 JSON 目录实现：格式与真实接口一致，便于离线复现与测试。

    文件形如::

        {
          "C123": {"stock": 5000, "lifecycle": "active", "price": 0.01,
                   "moq": 100, "lead_time_days": 3, "rohs": true,
                   "alternatives": 3, "package": "0603"},
          "C999": {"stock": 0, "lifecycle": "eol", "alternatives": 0}
        }

    键为供应商料号（大小写不敏感）；查不到的料号在 ``lookup`` 中返回 None。
    """

    enabled = True

    def __init__(self, path: str | Path, name: str = "本地目录") -> None:
        self.path = Path(path)
        self.name = f"{name}（{self.path.name}）"
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("供应链目录文件应为 {料号: 属性} 的 JSON 对象")
        self._entries: Dict[str, Dict[str, Any]] = {
            str(key).strip().upper(): (value if isinstance(value, dict) else {})
            for key, value in data.items()
        }

    def lookup(self, part_number: str) -> Optional[PartInfo]:
        entry = self._entries.get(part_number.strip().upper())
        if entry is None:
            return None
        return PartInfo(
            part_number=part_number,
            stock=_as_int(entry.get("stock")),
            lifecycle=str(entry.get("lifecycle") or ""),
            price=_as_float(entry.get("price")),
            moq=_as_int(entry.get("moq")),
            lead_time_days=_as_int(entry.get("lead_time_days")),
            rohs=_as_bool(entry.get("rohs")),
            alternatives=_as_int(entry.get("alternatives")),
            package=str(entry.get("package") or ""),
            raw=dict(entry),
        )

    def close(self) -> None:
        return None

    def status_line(self, total_parts: int) -> str:
        return f"供应链校验：已启用（来源 {self.name}，{total_parts} 个料号已核对）"


def _as_int(value: Any) -> Optional[int]:
    """宽容转换：接口给字符串数字也能接受；无法转换时留 None 表示未知。"""
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> Optional[bool]:
    """rohs 字段：true/false、"yes"/"no" 都接受，无法判断时留 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "yes", "y", "1", "是", "合规"}:
        return True
    if text in {"false", "no", "n", "0", "否", "不合规"}:
        return False
    return None


def open_provider(catalog: str | Path | None = None) -> SupplierProvider:
    """按配置构造数据源；未给路径时返回 :class:`NullProvider`（离线默认）。"""
    if not catalog:
        return NullProvider()
    path = Path(catalog)
    if not path.is_file():
        raise FileNotFoundError(f"供应链目录文件不存在：{path}")
    return CatalogProvider(path)


def collect_part_numbers(items: List[Any]) -> List[str]:
    """取出全部非空供应商料号（去重、保持顺序），用于统计与预取。"""
    seen: List[str] = []
    for item in items:
        part = (getattr(item, "supplier_pn", "") or "").strip()
        if part and part.upper() not in {s.upper() for s in seen}:
            seen.append(part)
    return seen


def fetch_infos(items: List[Any], provider: SupplierProvider) -> Dict[str, Optional[PartInfo]]:
    """批量查询并缓存：同一料号只查一次，避免重复请求与重复计费。

    两种“没有结果”要分开：
    - ``provider.lookup`` 返回 ``None``：确实查过且查无此料，规则层报 ``part_not_found``；
    - ``provider.lookup`` 抛异常：查询本身失败（断网/超时/限流），这里用带
      ``LOOKUP_ERROR_KEY`` 标记的占位 :class:`PartInfo` 记录，规则层跳过该料号，
      不会把网络抖动误报成“料号写错”。

    若 provider 提供 ``prefetch(parts)``（如立创商城数据源批量预取替代料数），
    这里会先调用一次；预取失败不影响后续逐个查询。
    """
    cache: Dict[str, Optional[PartInfo]] = {}
    if not getattr(provider, "enabled", False):
        return cache
    parts = collect_part_numbers(items)
    prefetch = getattr(provider, "prefetch", None)
    if callable(prefetch):
        try:
            prefetch(parts)
        except Exception:
            pass
    for part in parts:
        key = part.upper()
        if key in cache:
            continue
        try:
            cache[key] = provider.lookup(part)
        except Exception as exc:  # 单料号查询失败不应中断整个审计
            cache[key] = PartInfo(
                part_number=part,
                raw={LOOKUP_ERROR_KEY: f"{type(exc).__name__}: {exc}"},
            )
    return cache
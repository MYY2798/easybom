"""立创商城（szlcsc）实时查询数据源。

给 ``easybom audit --lcsc`` 用：不登录、不填 Key，直接查立创商城网页端对外的两个
公开查询接口，把库存 / 价格 / 起订量 / 生命周期 / RoHS / 封装 / 替代料数填进
:class:`easybom.supplier.PartInfo`，供应链 8 条规则即对真实商城数据生效。

两个接口（网页前端内部接口，非官方开放平台 API，字段可能随商城改版变动）：

- ``POST https://so.szlcsc.com/query/product``：按 C 编号搜索商品，返回
  ``stockNumber``（库存）、``productPriceList``（阶梯价）、``minBuyNumber``（起订量）、
  ``productCycle``（生命周期）、``isMarkAutoOffShelves``（自动下架）、
  ``encapsulationModel``（封装）、``rohsLabal``（RoHS 标记）等；
- ``POST https://icsearch.szlcsc.com/pc/p/sub/search/num``：批量查替代料数量 ``subNum``，
  用于“单一来源”判定（接口失败时该字段留空，不误报）。

工程约束：
- **网络错误 ≠ 查无此料**：请求失败抛 :class:`LcscLookupError`，由
  :func:`easybom.supplier.fetch_infos` 记成占位项，规则层跳过该料号；
- **本机缓存**：查询结果落 ``<配置目录>/lcsc_cache.json``（默认 24 小时有效），
  同日重跑同一块板子不再重复联网；可用 ``EASYBOM_LCSC_CACHE`` 改路径；
- **匿名额度与断点续查**：未登录时商城对同一 IP 有不多的查询次数限制（实测连续约
  23 个料号后返回 ``code=411 强制用户登录``）。额度用尽时抛 :class:`LcscQuotaExceeded`
  并熔断本次查询——不会误报任何结论，已查结果立即落缓存，报告页眉如实写“未核对 N 个”，
  稍后重跑同一命令只查还没缓存的料号（断点续查）。登录用户可用环境变量
  ``EASYBOM_LCSC_COOKIE`` 带上自己的商城 Cookie 以提高额度（可选）；
- **限速**：每次请求之间至少间隔 ``interval`` 秒，对商城接口保持礼貌节流。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from .supplier import PartInfo, _as_float, _as_int
from .userconfig import config_dir

SEARCH_URL = "https://so.szlcsc.com/query/product"
SUBSTITUTE_URL = "https://icsearch.szlcsc.com/pc/p/sub/search/num"
SEARCH_REFERER = "https://so.szlcsc.com/global.html"
SUB_REFERER = "https://www.szlcsc.com/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 EasyBOM/0.2"
)

DEFAULT_TTL_SECONDS = 24 * 3600
SUB_BATCH_SIZE = 50
_C_CODE_RE = re.compile(r"^C\d+$", re.IGNORECASE)

# 商城 productCycle 取值 -> 规则层统一生命周期
_EOL_CYCLES = {"stop_product", "stop", "eol", "obsolete", "discontinued"}
_NRND_CYCLES = {"nrnd", "not_recommended", "not recommended for new designs"}


class LcscLookupError(RuntimeError):
    """立创商城查询本身失败（超时/限流/返回结构异常），不代表料号不存在。"""


class LcscQuotaExceeded(LcscLookupError):
    """立创商城匿名查询额度用完（返回 code=411「强制用户登录」）。

    实测未登录查询同一 IP 连续约 23 个料号后触发；这不是料号有问题，
    而是商城要求登录。收到它后本次运行停止联网，已查结果已进缓存，
    稍后重跑会从还没缓存的料号继续查。
    """


def _normalize(part_number: Any) -> str:
    return str(part_number or "").strip().upper()


def default_cache_path() -> Path:
    """本机缓存文件路径；``EASYBOM_LCSC_CACHE`` 可覆盖（主要给测试/进阶用户）。"""
    override = os.getenv("EASYBOM_LCSC_CACHE", "").strip()
    if override:
        return Path(override)
    return config_dir() / "lcsc_cache.json"


def _post_json(
    url: str,
    payload: Dict[str, Any],
    referer: str,
    timeout: float = 10.0,
    retries: int = 2,
    backoff: float = 0.7,
    cookie: str = "",
) -> Dict[str, Any]:
    """POST JSON 并按需重试；4xx（除 429）不重试，网络错误/5xx/坏 JSON 退避重试。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    origin = "/".join(url.split("/", 3)[:3])
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
        "User-Agent": USER_AGENT,
        "Referer": referer,
        "Origin": origin,
    }
    if cookie:
        headers["Cookie"] = cookie
    last_error: Optional[LcscLookupError] = None
    for attempt in range(retries + 1):
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                text = response.read().decode("utf-8", errors="replace")
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("返回不是 JSON 对象")
            code = data.get("code")
            if code in (411, "411"):
                msg = data.get("msg") or "强制用户登录"
                raise LcscQuotaExceeded(f"立创商城匿名查询额度受限（code=411：{msg}）")
            if code not in (None, 200, "200"):
                raise LcscLookupError(f"商城接口返回 code={code} msg={data.get('msg')}")
            return data
        except urllib.error.HTTPError as exc:
            last_error = LcscLookupError(f"HTTP {exc.code}")
            if 400 <= exc.code < 500 and exc.code != 429:
                raise last_error from exc
        except LcscLookupError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_error = LcscLookupError(f"{type(exc).__name__}: {exc}")
        if attempt < retries:
            time.sleep(backoff * (attempt + 1))
    raise last_error or LcscLookupError("请求失败")


def _rohs_from_label(label: Any) -> Optional[bool]:
    """把商城的 RoHS 标记转成三态：True 合规 / False 明确非 RoHS / None 没标。"""
    text = str(label or "").strip().lower()
    if not text or "rohs" not in text and "环保" not in text:
        return None
    negative = ("非", "无", "not", "no ", "no-", "non")
    if any(token in text for token in negative):
        return False
    return True


def _cycle_to_lifecycle(cycle: Any, auto_off_shelves: Any = None) -> str:
    """productCycle + 自动下架标记 -> 统一生命周期词（规则层只认 eol / nrnd / active）。"""
    text = str(cycle or "").strip().lower()
    if text in _EOL_CYCLES:
        return "eol"
    if text in _NRND_CYCLES:
        return "nrnd"
    if str(auto_off_shelves or "").strip().lower() == "yes":
        return "eol"
    return "active"


class LcscProvider:
    """立创商城实时数据源，实现 :class:`easybom.supplier.SupplierProvider` 协议。"""

    name = "立创商城"
    enabled = True

    def __init__(
        self,
        cache_path: str | Path | None = None,
        *,
        timeout: float = 10.0,
        interval: float = 0.25,
        ttl: float = DEFAULT_TTL_SECONDS,
        retries: int = 2,
        progress: Optional[Callable[[int, int, str], None]] = None,
        clock: Callable[[], float] | None = None,
        quota_cooldown: float = 600.0,
        cookie: Optional[str] = None,
    ) -> None:
        self.cache_path = Path(cache_path) if cache_path else default_cache_path()
        self.timeout = timeout
        self.interval = interval
        self.ttl = ttl
        self.retries = retries
        self.progress = progress
        self._clock = clock or time.time
        self.quota_cooldown = quota_cooldown
        # 可选：登录用户自己的商城 Cookie（环境变量 EASYBOM_LCSC_COOKIE），提高查询额度
        self.cookie = (
            cookie if cookie is not None else os.getenv("EASYBOM_LCSC_COOKIE", "")
        ).strip()

        # 本次运行统计（写进报告页眉的“供应链校验”行）
        self.fetched = 0
        self.cache_hits = 0
        self.cache_found = 0
        self.cache_not_found = 0
        self.failures = 0
        self.not_found = 0
        self.quota_hits = 0
        self.skipped_by_quota = 0
        self._latest_data_ts: Optional[float] = None

        self._memory: Dict[str, Dict[str, Any]] = self._load_cache()
        self._dirty = 0
        self._total = 0
        self._done = 0
        self._last_request = 0.0
        self._subnum: Dict[str, int] = {}
        self._sub_down_until = 0.0
        self._quota_until = 0.0

    # ---- 缓存读写 ----

    def _load_cache(self) -> Dict[str, Dict[str, Any]]:
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, dict):
            return {}
        return {k.upper(): v for k, v in entries.items() if isinstance(v, dict)}

    def _flush(self, force: bool = False) -> None:
        if not self._dirty:
            return
        if not force and self._dirty < 10:
            return
        payload = {
            "_meta": {
                "source": "立创商城（so.szlcsc.com / icsearch.szlcsc.com）",
                "note": "EasyBOM 本机查询缓存，可随时删除；过期条目会自动重新查询",
            },
            "entries": self._memory,
        }
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.cache_path)
            self._dirty = 0
        except OSError:
            # 缓存写不进去（只读目录/磁盘满）不能影响本次审计
            pass

    def _remember(self, key: str, entry: Optional[Dict[str, Any]]) -> None:
        if entry is None:
            self._memory.pop(key, None)
        else:
            self._memory[key] = entry
        self._dirty += 1
        if self._dirty >= 10:
            self._flush(force=True)

    def _expired(self, entry: Dict[str, Any]) -> bool:
        try:
            fetched_at = float(entry.get("fetched_at") or 0)
        except (TypeError, ValueError):
            return True
        return (self._clock() - fetched_at) > self.ttl

    @staticmethod
    def _info_from_entry(part_number: str, entry: Dict[str, Any]) -> Optional[PartInfo]:
        """缓存条目 -> PartInfo；``found=false`` 表示上次查过确实没有这个料号。"""
        if not entry.get("found"):
            return None
        info = entry.get("info") or {}
        return PartInfo(
            part_number=part_number,
            stock=_as_int(info.get("stock")),
            lifecycle=str(info.get("lifecycle") or ""),
            price=_as_float(info.get("price")),
            moq=_as_int(info.get("moq")),
            lead_time_days=_as_int(info.get("lead_time_days")),
            rohs=info.get("rohs") if isinstance(info.get("rohs"), bool) else None,
            alternatives=_as_int(info.get("alternatives")),
            package=str(info.get("package") or ""),
            raw=dict(info.get("raw") or {}),
        )

    # ---- 请求节流 ----

    def _throttle(self) -> None:
        if self.interval <= 0:
            return
        wait = self._last_request + self.interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def _post(self, url: str, payload: Dict[str, Any], referer: str) -> Dict[str, Any]:
        self._throttle()
        kwargs: Dict[str, Any] = {"timeout": self.timeout, "retries": self.retries}
        if self.cookie:
            kwargs["cookie"] = self.cookie
        try:
            return _post_json(url, payload, referer, **kwargs)
        finally:
            self._last_request = time.monotonic()

    # ---- 替代料数量（批量预取 + 单料号兜底） ----

    def _fetch_subnum_batch(self, codes: Sequence[str]) -> None:
        """批量查替代料数量；失败时把替代料接口静默 60 秒，不拖慢主查询也不误报。"""
        if not codes:
            return
        if time.monotonic() < self._sub_down_until:
            return
        try:
            data = self._post(
                SUBSTITUTE_URL,
                {"productCodes": list(codes), "source": "productDetailTop"},
                SUB_REFERER,
            )
        except LcscQuotaExceeded:
            # 替代料接口也受限：停查替代料，并把主查询的熔断也打开
            self._sub_down_until = time.monotonic() + 60.0
            self._quota_until = max(self._quota_until, time.monotonic() + self.quota_cooldown)
            return
        except Exception:
            self._sub_down_until = time.monotonic() + 60.0
            return
        rows = data.get("result")
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = _normalize(row.get("productCode"))
            num = _as_int(row.get("subNum"))
            if code and num is not None:
                self._subnum[code] = num

    def prefetch(self, parts: Sequence[str]) -> None:
        """在逐个查询前先把替代料数量批量查好（每批 50 个），并记下总进度。"""
        keys: List[str] = []
        for part in parts:
            key = _normalize(part)
            if not key or not _C_CODE_RE.match(key):
                continue
            if key in keys:
                continue
            cached = self._memory.get(key)
            if cached is not None and not self._expired(cached):
                continue  # 命中缓存的料号不用查替代料
            keys.append(key)
        self._total = len(parts)
        for start in range(0, len(keys), SUB_BATCH_SIZE):
            if time.monotonic() < self._sub_down_until:
                break
            self._fetch_subnum_batch(keys[start : start + SUB_BATCH_SIZE])

    def _alternatives_for(self, key: str) -> Optional[int]:
        if key in self._subnum:
            return self._subnum[key]
        if not _C_CODE_RE.match(key):
            return None
        self._fetch_subnum_batch([key])
        return self._subnum.get(key)

    # ---- 搜索接口解析 ----

    @staticmethod
    def _pick_exact(payload: Dict[str, Any], key: str) -> Optional[Dict[str, Any]]:
        """从搜索结果里挑出 productCode 完全等于目标 C 编号的那条；结构异常抛错。"""
        result = payload.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("searchResult"), dict):
            raise LcscLookupError("立创商城搜索返回结构异常（缺少 searchResult）")
        records = result["searchResult"].get("productRecordList") or []
        for record in records:
            if not isinstance(record, dict):
                continue
            product = record.get("productVO") or {}
            if _normalize(product.get("productCode")) == key:
                return record
        return None

    def _info_from_record(self, key: str, record: Dict[str, Any]) -> PartInfo:
        product = record.get("productVO") or {}
        price: Optional[float] = None
        tiers = [t for t in (product.get("productPriceList") or []) if isinstance(t, dict)]
        if tiers:
            # 取最小起订档的单价（通常就是 1+ 那一档），用于成本缺失提示
            tiers.sort(key=lambda t: _as_int(t.get("startPurchasedNumber")) or 0)
            price = _as_float(tiers[0].get("productPrice"))
        rohs_label = record.get("rohsLabal") or product.get("rohsLabal")
        lifecycle = _cycle_to_lifecycle(product.get("productCycle"), product.get("isMarkAutoOffShelves"))
        return PartInfo(
            part_number=key,
            stock=_as_int(product.get("stockNumber")),
            lifecycle=lifecycle,
            price=price,
            moq=_as_int(product.get("minBuyNumber")),
            lead_time_days=_as_int(product.get("deliveryTimeWayDays")),
            rohs=_rohs_from_label(rohs_label),
            alternatives=self._alternatives_for(key),
            package=str(product.get("encapsulationModel") or "").strip(),
            raw={
                "productCode": product.get("productCode"),
                "productId": product.get("productId"),
                "productModel": product.get("productModel"),
                "productCycle": product.get("productCycle"),
                "rohsLabal": rohs_label,
                "smtLabel": product.get("smtLabel"),
            },
        )

    @staticmethod
    def _entry_from_info(info: PartInfo, fetched_at: float) -> Dict[str, Any]:
        return {
            "fetched_at": fetched_at,
            "found": True,
            "info": {
                "stock": info.stock,
                "lifecycle": info.lifecycle,
                "price": info.price,
                "moq": info.moq,
                "lead_time_days": info.lead_time_days,
                "rohs": info.rohs,
                "alternatives": info.alternatives,
                "package": info.package,
                "raw": info.raw,
            },
        }

    def _touch_data_ts(self, ts: Optional[float]) -> None:
        if ts is not None and (self._latest_data_ts is None or ts > self._latest_data_ts):
            self._latest_data_ts = ts

    def _tick(self, part_number: str) -> None:
        self._done += 1
        if self.progress is not None:
            try:
                self.progress(self._done, self._total or self._done, part_number)
            except Exception:
                pass

    # ---- SupplierProvider 协议 ----

    def lookup(self, part_number: str) -> Optional[PartInfo]:
        key = _normalize(part_number)
        if not key:
            return None
        cached = self._memory.get(key)
        if cached is not None and not self._expired(cached):
            self.cache_hits += 1
            self._touch_data_ts(_as_float(cached.get("fetched_at")))
            self._tick(part_number)
            info = self._info_from_entry(key, cached)
            if info is None:
                self.cache_not_found += 1
            else:
                self.cache_found += 1
            return info

        # 匿名额度已用完：本次运行不再联网，但缓存命中照常服务
        if time.monotonic() < self._quota_until:
            self.skipped_by_quota += 1
            self._tick(part_number)
            raise LcscQuotaExceeded(
                f"{key}: 立创商城匿名查询额度受限，本次已停止联网（已查进度已缓存，稍后重跑续查）"
            )

        try:
            data = self._post(
                SEARCH_URL,
                {"keyword": key, "currentPage": 1, "pageSize": 20},
                SEARCH_REFERER,
            )
            record = self._pick_exact(data, key)
        except LcscQuotaExceeded as exc:
            self.quota_hits += 1
            self._quota_until = time.monotonic() + self.quota_cooldown
            self._tick(part_number)
            raise LcscQuotaExceeded(f"{key}: {exc}") from exc
        except LcscLookupError as exc:
            self.failures += 1
            self._tick(part_number)
            raise LcscLookupError(f"{key}: {exc}") from exc
        except Exception as exc:  # 解析阶段的意外错误同样按“查询失败”处理
            self.failures += 1
            self._tick(part_number)
            raise LcscLookupError(f"{key}: {type(exc).__name__}: {exc}") from exc

        self.fetched += 1
        now = self._clock()
        self._touch_data_ts(now)
        try:
            if record is None:
                self.not_found += 1
                self._remember(key, {"fetched_at": now, "found": False})
                return None
            info = self._info_from_record(key, record)
        except Exception as exc:
            self.failures += 1
            self._tick(part_number)
            raise LcscLookupError(f"{key}: 解析失败 {type(exc).__name__}: {exc}") from exc
        self._remember(key, self._entry_from_info(info, now))
        self._tick(part_number)
        return info

    def quotes(self) -> Dict[str, Dict[str, Any]]:
        """把本次已核对到的料号报价整理出来（只读内存缓存，不额外联网）。

        用于审计台的「打样下单清单」展示参考单价 / 起订量 / 预计小计；
        未核对或查无此料的料号不在这里，页面会显示「以立创页面为准」。
        """
        out: Dict[str, Dict[str, Any]] = {}
        for key, entry in self._memory.items():
            if not isinstance(entry, dict) or not entry.get("found") or self._expired(entry):
                continue
            info = entry.get("info") or {}
            raw = info.get("raw") or {}
            out[key] = {
                "price": _as_float(info.get("price")),
                "moq": _as_int(info.get("moq")),
                "stock": _as_int(info.get("stock")),
                "leadTimeDays": _as_int(info.get("lead_time_days")),
                "lifecycle": str(info.get("lifecycle") or ""),
                "package": str(info.get("package") or ""),
                "model": str(raw.get("productModel") or ""),
                "productId": raw.get("productId"),
                "alternatives": _as_int(info.get("alternatives")),
                "url": f"https://so.szlcsc.com/global.html?k={key}",
            }
        return out

    def close(self) -> None:
        self._flush(force=True)

    def coverage(self, total_parts: int) -> Dict[str, Any]:
        """供应链核对覆盖率与状态拆分（给报告/API 用，不额外联网）。

        明确区分：已核实、查无此料、查询失败、额度跳过、未核对；带来源与本机缓存
        最近数据时间，避免只给一句“已核对 N”看不出到底覆盖了多少。
        """
        total = max(0, int(total_parts or 0))
        checked = min(total, self.fetched + self.cache_hits) if total else self.fetched + self.cache_hits
        real_found = max(0, self.fetched - self.not_found)
        verified = real_found + self.cache_found
        not_found = self.not_found + self.cache_not_found
        unchecked = max(0, total - (self.fetched + self.cache_hits))
        pct = round((self.fetched + self.cache_hits) / total * 100) if total else 0
        updated = ""
        if self._latest_data_ts:
            updated = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._latest_data_ts))
        return {
            "source": self.name,
            "total": total,
            "checked": checked,
            "fetched": self.fetched,
            "cacheHits": self.cache_hits,
            "verified": verified,
            "notFound": not_found,
            "failed": self.failures,
            "skippedByQuota": self.skipped_by_quota,
            "unchecked": unchecked,
            "coveragePercent": pct,
            "quotaLimited": bool(self.quota_hits or self.skipped_by_quota),
            "dataUpdatedAt": updated,
        }

    def status_line(self, total_parts: int) -> str:
        checked = self.fetched + self.cache_hits
        unchecked = max(0, total_parts - checked)
        cov = self.coverage(total_parts)
        detail = f"{total_parts} 个料号：已核对 {checked}（实查 {self.fetched}、缓存 {self.cache_hits}）"
        if self.not_found or self.cache_not_found:
            detail += f"、查无此料 {self.not_found + self.cache_not_found}"
        if self.failures:
            detail += f"、查询失败 {self.failures}（已跳过，不误报）"
        if (self.quota_hits or self.skipped_by_quota) and unchecked > 0:
            detail += f"、未核对 {unchecked}（立创商城匿名额度受限，进度已缓存，重跑自动续查）"
        stamp = ""
        if self._latest_data_ts:
            stamp = "，数据时间 " + time.strftime("%Y-%m-%d %H:%M", time.localtime(self._latest_data_ts))
        return (
            f"供应链校验：已启用（来源 {self.name}实时查询；{detail}，"
            f"覆盖率 {cov['coveragePercent']}%{stamp}）"
        )
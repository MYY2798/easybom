"""立创商城实时数据源回归：字段映射、查无此料 vs 查询失败、缓存与替代料降级。

全部用假的 ``_post_json`` 返回构造真实接口形状的报文，测试过程不联网。
"""
import json
from pathlib import Path

import pytest

from easybom import lcsc
from easybom.lcsc import LcscProvider, LcscLookupError, LcscQuotaExceeded
from easybom.model import BomItem
from easybom.rules import audit_items
from easybom.supplier import LOOKUP_ERROR_KEY, fetch_infos

ROOT = Path(__file__).resolve().parent.parent


def _product(code="C25804", rohs="RoHS", **pv_overrides):
    """按实测的 so.szlcsc.com/query/product 返回形状造一条商品。"""
    pv = {
        "productCode": code,
        "productId": 26547,
        "productModel": "0603WAF1002T5E",
        "encapsulationModel": "0603",
        "stockNumber": 3348540,
        "validStockNumber": 33485,
        "productCycle": "normal",
        "minBuyNumber": 1,
        "productMinEncapsulationNumber": 5000,
        "rohsLabal": "",
        "hasStockNow": "yes",
        "productStockStatus": "yes",
        "isMarkAutoOffShelves": None,
        "smtLabel": "SMT基础库",
        "deliveryTimeWayDays": None,
        "productPriceList": [
            {"startPurchasedNumber": 10, "endPurchasedNumber": 49, "productPrice": 0.0079},
            {"startPurchasedNumber": 1, "endPurchasedNumber": 9, "productPrice": 0.0101},
        ],
    }
    pv.update(pv_overrides)
    return {"productVO": pv, "rohsLabal": rohs, "totalStockNumber": 3348500}


class FakeLcsc:
    """假的立创接口：记录请求并按 ``products`` 返回搜索结果与替代料数。"""

    def __init__(self, products=None, *, search_error=None, sub_error=None, quota_after=None):
        self.products = products or {}
        self.search_error = search_error
        self.sub_error = sub_error
        self.quota_after = quota_after
        self.ok_count = 0
        self.search_calls = []
        self.sub_calls = []

    def __call__(self, url, payload, referer, timeout=10.0, retries=2, backoff=0.7, **kwargs):
        if url == lcsc.SEARCH_URL:
            self.search_calls.append(payload["keyword"])
            if self.search_error:
                raise self.search_error
            if self.quota_after is not None and self.ok_count >= self.quota_after:
                raise LcscQuotaExceeded("立创商城匿名查询额度受限（code=411：强制用户登录！！！）")
            self.ok_count += 1
            records = self.products.get(payload["keyword"].upper(), [])
            return {
                "code": 200,
                "ok": True,
                "result": {
                    "totalCount": len(records),
                    "searchResult": {"productRecordList": records},
                },
            }
        if url == lcsc.SUBSTITUTE_URL:
            codes = payload["productCodes"]
            self.sub_calls.append(list(codes))
            if self.sub_error:
                raise self.sub_error
            return {
                "code": 200,
                "ok": True,
                "result": [
                    {"productCode": code, "subNum": 5 if code.upper() in self.products else 0}
                    for code in codes
                ],
            }
        raise AssertionError(f"unexpected url: {url}")


def _provider(tmp_path, fake, monkeypatch, **kwargs):
    monkeypatch.setattr(lcsc, "_post_json", fake)
    kwargs.setdefault("interval", 0)
    kwargs.setdefault("retries", 0)
    return LcscProvider(cache_path=tmp_path / "lcsc_cache.json", **kwargs)


def _item(ref, part, quantity=1, footprint="0603", category="电阻"):
    return BomItem(
        designators=[ref],
        comment="10kΩ",
        value="10kΩ",
        footprint=footprint,
        mpn="RES-A",
        supplier_pn=part,
        quantity=quantity,
        category=category,
        quantity_raw=str(quantity),
    )


def test_lcsc_lookup_maps_real_payload_fields(tmp_path, monkeypatch):
    fake = FakeLcsc({"C25804": [_product()]})
    provider = _provider(tmp_path, fake, monkeypatch)

    info = provider.lookup("c25804")  # 大小写不敏感

    assert info is not None
    assert info.part_number == "C25804"
    assert info.stock == 3348540
    assert info.moq == 1
    assert info.price == pytest.approx(0.0101)   # 取 1+ 那一档，不按返回顺序硬取
    assert info.rohs is True
    assert info.package == "0603"
    assert info.lifecycle == "active"
    assert info.alternatives == 5                # 来自替代料接口 subNum
    assert info.raw["productModel"] == "0603WAF1002T5E"
    assert fake.search_calls == ["C25804"]


def test_lcsc_not_found_is_distinct_from_wrong_search_hit(tmp_path, monkeypatch):
    # 搜 C1 返回的是 C100：不是目标料号，必须当查无此料
    fake = FakeLcsc({"C1": [_product("C100")]})
    provider = _provider(tmp_path, fake, monkeypatch)

    assert provider.lookup("C1") is None
    assert provider.not_found == 1
    # 查无此料也进缓存：第二次直接命中，不再打接口
    assert provider.lookup("C1") is None
    assert provider.cache_hits == 1
    assert fake.search_calls == ["C1"]


def test_lcsc_prefetch_batches_substitutes_and_lookup_reuses_them(tmp_path, monkeypatch):
    products = {f"C{1000 + i}": [_product(f"C{1000 + i}")] for i in range(120)}
    fake = FakeLcsc(products)
    provider = _provider(tmp_path, fake, monkeypatch)
    parts = [f"C{1000 + i}" for i in range(120)]

    provider.prefetch(parts)

    assert [len(batch) for batch in fake.sub_calls] == [50, 50, 20]
    info = provider.lookup("C1000")
    assert info.alternatives == 5
    assert len(fake.sub_calls) == 3              # 预取过的料号不再补查替代料


def test_lcsc_lifecycle_and_rohs_mapping(tmp_path, monkeypatch):
    products = {
        "C10": [_product("C10", productCycle="stop_product")],
        "C11": [_product("C11", isMarkAutoOffShelves="yes")],
        "C12": [_product("C12", rohs="RoHS 2.0")],
        "C13": [_product("C13", rohs=None)],
        "C14": [_product("C14", rohs="非RoHS")],
    }
    fake = FakeLcsc(products)
    provider = _provider(tmp_path, fake, monkeypatch)

    assert provider.lookup("C10").is_eol
    assert provider.lookup("C11").is_eol
    assert provider.lookup("C12").rohs is True
    assert provider.lookup("C13").rohs is None   # 商城没标 ≠ 非 RoHS，不能误报
    assert provider.lookup("C14").rohs is False


def test_lcsc_network_failure_raises_and_is_not_cached(tmp_path, monkeypatch):
    fake = FakeLcsc(search_error=LcscLookupError("连接超时"))
    provider = _provider(tmp_path, fake, monkeypatch)

    with pytest.raises(LcscLookupError):
        provider.lookup("C25804")
    assert provider.failures == 1

    # 审计不中断，也不能把查询失败误报成“料号查不到”
    infos = fetch_infos([_item("R1", "C25804")], provider)
    assert LOOKUP_ERROR_KEY in infos["C25804"].raw
    issues = audit_items([_item("R1", "C25804")], provider=provider)
    assert "part_not_found" not in {i.rule for i in issues}

    # 恢复网络后重查成功：失败结果不进缓存
    fake.search_error = None
    fake.products["C25804"] = [_product()]
    info = provider.lookup("C25804")
    assert info is not None and info.stock == 3348540


def test_lcsc_substitute_failure_keeps_alternatives_unknown(tmp_path, monkeypatch):
    products = {"C100": [_product("C100")], "C101": [_product("C101")]}
    fake = FakeLcsc(products, sub_error=LcscLookupError("sub api down"))
    provider = _provider(tmp_path, fake, monkeypatch)

    info = provider.lookup("C100")
    assert info.alternatives is None             # 未知就留空，不瞎猜 0

    issues = audit_items([_item("R1", "C100")], provider=provider)
    assert "single_source" not in {i.rule for i in issues}
    # 替代料接口挂了就静默一段时间，不会每个料号都去撞一次
    assert len(fake.sub_calls) == 1
    provider.lookup("C101")
    assert len(fake.sub_calls) == 1


def test_lcsc_cache_persists_between_runs_and_expires(tmp_path, monkeypatch):
    now = [1000.0]
    fake = FakeLcsc({"C25804": [_product()]})
    first = _provider(tmp_path, fake, monkeypatch, ttl=3600, clock=lambda: now[0])
    assert first.lookup("C25804").stock == 3348540
    first.close()
    cache_file = tmp_path / "lcsc_cache.json"
    assert cache_file.is_file()
    assert "C25804" in json.loads(cache_file.read_text(encoding="utf-8"))["entries"]

    # 第二次运行：直接命中本机缓存，不再联网
    second = _provider(tmp_path, fake, monkeypatch, ttl=3600, clock=lambda: now[0])
    info = second.lookup("C25804")
    assert info.stock == 3348540
    assert second.cache_hits == 1 and second.fetched == 0
    assert len(fake.search_calls) == 1

    # 过期后重新联网
    now[0] += 7200
    third = _provider(tmp_path, fake, monkeypatch, ttl=3600, clock=lambda: now[0])
    assert third.lookup("C25804").stock == 3348540
    assert third.fetched == 1
    assert len(fake.search_calls) == 2


def test_lcsc_corrupt_cache_file_is_ignored(tmp_path, monkeypatch):
    cache_file = tmp_path / "lcsc_cache.json"
    cache_file.write_text("{not json", encoding="utf-8")
    fake = FakeLcsc({"C25804": [_product()]})
    provider = _provider(tmp_path, fake, monkeypatch)
    assert provider.lookup("C25804").stock == 3348540


def test_lcsc_quota_exceeded_stops_network_and_reports_partial(tmp_path, monkeypatch):
    """匿名额度用完（411）：立即熔断不再打接口，未核对部分如实标注、绝不误报。"""
    products = {f"C{2000 + i}": [_product(f"C{2000 + i}")] for i in range(5)}
    fake = FakeLcsc(products, quota_after=2)
    provider = _provider(tmp_path, fake, monkeypatch)
    items = [_item(f"R{i}", f"C{2000 + i}") for i in range(5)]

    issues = audit_items(items, provider=provider)

    assert provider.fetched == 2
    assert provider.quota_hits == 1
    assert provider.skipped_by_quota == 2
    assert len(fake.search_calls) == 3          # 2 次成功 + 1 次撞到 411，之后不再发请求
    assert "part_not_found" not in {i.rule for i in issues}
    line = provider.status_line(5)
    assert "已核对 2" in line and "未核对 3" in line and "匿名额度受限" in line
    provider.close()


def test_lcsc_resume_after_quota_reuses_cache(tmp_path, monkeypatch):
    """额度受限中断后重跑：已缓存的料号直接命中，只补查还没缓存的料号。"""
    products = {f"C{2000 + i}": [_product(f"C{2000 + i}", stockNumber=100 + i)] for i in range(5)}
    fake = FakeLcsc(products, quota_after=2)
    items = [_item(f"R{i}", f"C{2000 + i}") for i in range(5)]
    first = _provider(tmp_path, fake, monkeypatch)
    audit_items(items, provider=first)
    first.close()

    fake.quota_after = None                     # 额度恢复
    calls_before = len(fake.search_calls)
    second = _provider(tmp_path, fake, monkeypatch)
    infos = fetch_infos(items, second)
    second.close()

    assert second.cache_hits == 2
    assert second.fetched == 3
    assert len(fake.search_calls) - calls_before == 3
    assert infos["C2000"].stock == 100
    assert infos["C2004"].stock == 104


def test_post_json_maps_411_to_quota_exceeded_without_retry(monkeypatch):
    """底层报文 code=411 要识别为额度受限，且不能当网络抖动去重试。"""
    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return '{"code":411,"msg":"强制用户登录！！！"}'.encode("utf-8")

    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(request)
        return _Response()

    monkeypatch.setattr(lcsc.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(LcscQuotaExceeded):
        lcsc._post_json(lcsc.SEARCH_URL, {"keyword": "C1"}, lcsc.SEARCH_REFERER, retries=2, backoff=0)
    assert len(calls) == 1


def test_status_line_reports_realtime_counts(tmp_path, monkeypatch):
    fake = FakeLcsc({"C25804": [_product()]})
    provider = _provider(tmp_path, fake, monkeypatch)
    provider.lookup("C25804")
    provider.lookup("C999")
    line = provider.status_line(2)
    assert "立创商城实时查询" in line
    assert "实查 2" in line
    assert "查无此料 1" in line
    assert "数据时间" in line


def test_cli_lcsc_flag_uses_realtime_provider(tmp_path, monkeypatch):
    """--lcsc 走立创数据源：报告页眉标注来源，缓存落到配置目录。"""
    from easybom.cli import main

    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))

    def fake(url, payload, referer, timeout=10.0, retries=2, backoff=0.7, **kwargs):
        if url == lcsc.SEARCH_URL:
            code = payload["keyword"].upper()
            records = [] if code == "C999" else [_product(code, stockNumber=5000)]
            return {"code": 200, "result": {"searchResult": {"productRecordList": records}}}
        return {
            "code": 200,
            "result": [{"productCode": c, "subNum": 3} for c in payload["productCodes"]],
        }

    monkeypatch.setattr(lcsc, "_post_json", fake)
    out = tmp_path / "report.md"
    assert main(["audit", str(ROOT / "cases" / "demo_all_v2.csv"), "-o", str(out), "--lcsc"]) == 0
    text = out.read_text(encoding="utf-8")
    assert "供应链校验：已启用（来源 立创商城实时查询" in text
    assert "实查 15" in text
    assert (tmp_path / "cfg" / "lcsc_cache.json").is_file()

def test_coverage_reports_percent_and_state_breakdown(tmp_path, monkeypatch):
    fake = FakeLcsc({"C25804": [_product()]})
    provider = _provider(tmp_path, fake, monkeypatch)
    provider.lookup("C25804")
    provider.lookup("C999")

    cov = provider.coverage(4)
    assert cov["total"] == 4 and cov["checked"] == 2
    assert cov["verified"] == 1 and cov["notFound"] == 1
    assert cov["failed"] == 0 and cov["unchecked"] == 2
    assert cov["coveragePercent"] == 50
    assert "覆盖率 50%" in provider.status_line(4)
    provider.close()


def test_coverage_tracks_cached_not_found_and_quota_skips(tmp_path, monkeypatch):
    fake = FakeLcsc({"C25804": [_product()]}, quota_after=2)
    provider = _provider(tmp_path, fake, monkeypatch)
    provider.lookup("C25804")
    provider.lookup("C999")          # 第二次真实查询查无此料并进入缓存
    try:
        provider.lookup("C2000")     # 撞额度，记 quota_hits
    except LcscQuotaExceeded:
        pass
    try:
        provider.lookup("C2001")     # 额度冷却期内直接跳过
    except LcscQuotaExceeded:
        pass
    cov = provider.coverage(5)
    assert cov["quotaLimited"] is True
    assert cov["skippedByQuota"] == 1
    assert cov["notFound"] == 1
    assert "覆盖率" in provider.status_line(5)
    provider.close()

    fake.quota_after = None
    second = _provider(tmp_path, fake, monkeypatch)
    assert second.lookup("C999") is None   # 命中“查无此料”缓存
    cov2 = second.coverage(1)
    assert cov2["cacheHits"] == 1 and cov2["notFound"] == 1 and cov2["verified"] == 0
    second.close()

"""供应链接入层回归：默认零影响、接入后规则生效、缺失字段不误判。

这些用例全部离线运行，用本地 JSON 目录代替真实商城接口，
验证"接口预留"这条链路在接入前后行为正确。
"""
import json
from pathlib import Path

import pytest

from easybom.model import BomItem
from easybom.rules import audit_items
from easybom.supplier import (
    CatalogProvider,
    NullProvider,
    collect_part_numbers,
    fetch_infos,
    open_provider,
)

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "cases" / "supply_catalog_sample.json"

SUPPLY_RULES = {
    "part_not_found",
    "part_lifecycle_risk",
    "stock_insufficient",
    "single_source",
    "footprint_supplier_mismatch",
    "moq_below",
    "price_missing",
    "rohs_risk",
}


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


def test_null_provider_keeps_result_identical():
    """未接入数据源时，供应链规则一条都不能出，结果与纯离线审计一致。"""
    items = [_item("R1", "C123"), _item("R2", "C999")]
    offline = audit_items(items)
    with_null = audit_items(items, provider=NullProvider())
    assert {i.rule for i in offline} == {i.rule for i in with_null}
    assert not ({i.rule for i in with_null} & SUPPLY_RULES)


def test_open_provider_defaults_to_null():
    provider = open_provider(None)
    assert provider.enabled is False
    assert provider.lookup("C123") is None


def test_open_provider_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        open_provider(tmp_path / "nope.json")


def test_catalog_lookup_is_case_insensitive():
    provider = CatalogProvider(SAMPLE)
    assert provider.lookup("c123") is not None
    assert provider.lookup("C123").stock == 5000
    assert provider.lookup("不会存在的料号") is None


def test_each_supply_rule_fires_on_sample_catalog():
    """样例目录刻意构造了各类问题，逐条验证规则能命中。"""
    items = [
        _item("R1", "C999", 1),                    # 查不到
        _item("C9", "C333", 1, category="电容"),    # EOL + 无替代 + 非 RoHS + 库存 0 + MOQ 500
        _item("C5", "C222", 2, category="电容"),    # NRND + 库存 50 不足 + 单一来源
    ]
    issues = audit_items(items, provider=CatalogProvider(SAMPLE))
    rules = {issue.rule for issue in issues}
    for rule in ("part_not_found", "part_lifecycle_risk", "stock_insufficient",
                 "single_source", "moq_below", "rohs_risk"):
        assert rule in rules, f"{rule} 未命中"


def test_supply_rules_skip_unknown_fields():
    """接口不提供的字段必须跳过：只有 stock 一个字段时，不应报 MOQ/价格/RoHS。"""
    provider = CatalogProvider.__new__(CatalogProvider)
    provider.path = Path("stub.json")
    provider.name = "stub"
    provider._entries = {"C1": {"stock": 10}}
    issues = audit_items([_item("R1", "C1")], provider=provider)
    rules = {issue.rule for issue in issues}
    assert "stock_insufficient" not in rules
    assert "moq_below" not in rules
    assert "rohs_risk" not in rules
    # 没给 price 字段时会提示成本不完整，这是有意为之的 Info 提示
    assert "price_missing" in rules


def test_footprint_supplier_mismatch_detects_wrong_footprint():
    """料号官方封装 0603，BOM 填 0805，应报封装挂错。"""
    provider = CatalogProvider.__new__(CatalogProvider)
    provider.path = Path("stub.json")
    provider.name = "stub"
    provider._entries = {"C1": {"stock": 999, "package": "0603", "price": 0.01,
                                "alternatives": 2, "rohs": True}}
    issues = audit_items([_item("R1", "C1", footprint="0805")], provider=provider)
    assert "footprint_supplier_mismatch" in {i.rule for i in issues}

    # 封装一致时不报
    same = audit_items([_item("R1", "C1", footprint="0603")], provider=provider)
    assert "footprint_supplier_mismatch" not in {i.rule for i in same}


def test_fetch_infos_caches_and_skips_disabled():
    items = [_item("R1", "C123"), _item("R2", "C123")]
    assert collect_part_numbers(items) == ["C123"]      # 去重
    assert fetch_infos(items, NullProvider()) == {}      # 未启用不查询

    infos = fetch_infos(items, CatalogProvider(SAMPLE))
    assert list(infos) == ["C123"]
    assert infos["C123"].stock == 5000


def test_provider_failure_does_not_break_audit():
    """接入真实接口后单料号报错，不应中断整个审计。"""
    class BrokenProvider:
        name = "坏接口"
        enabled = True

        def lookup(self, part_number):
            raise RuntimeError("network down")

        def close(self):
            pass

    issues = audit_items([_item("R1", "C1")], provider=BrokenProvider())
    # 查询异常按"查不到"处理：给出提示但不抛异常
    assert "part_not_found" in {i.rule for i in issues}


def test_cli_catalog_flag_writes_status(tmp_path):
    """--catalog 生效时，报告要标注已启用；不传时标注未启用。"""
    from easybom.cli import main

    out_with = tmp_path / "with.md"
    assert main(["audit", str(ROOT / "cases" / "demo_all_v2.csv"),
                 "-o", str(out_with), "--catalog", str(SAMPLE)]) == 0
    text_with = out_with.read_text(encoding="utf-8")
    assert "供应链校验：已启用" in text_with

    out_without = tmp_path / "without.md"
    assert main(["audit", str(ROOT / "cases" / "demo_all_v2.csv"), "-o", str(out_without)]) == 0
    text_without = out_without.read_text(encoding="utf-8")
    assert "供应链校验：未启用" in text_without
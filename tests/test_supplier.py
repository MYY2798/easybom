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
    """接入真实接口后单料号报错，不应中断整个审计，也不能误报成“查无此料”。"""
    class BrokenProvider:
        name = "坏接口"
        enabled = True

        def lookup(self, part_number):
            raise RuntimeError("network down")

        def close(self):
            pass

    issues = audit_items([_item("R1", "C1")], provider=BrokenProvider())
    # 查询失败 ≠ 查无此料：该料号整条跳过，不产生任何供应链结论
    assert not ({i.rule for i in issues} & SUPPLY_RULES)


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

# ---- 封装兼容判定：来自 S13 梁山派等真实板的“商城封装 vs EDA 封装”对照 ----

from easybom.rules import _footprint_compatible, _package_key  # noqa: E402


@pytest.mark.parametrize(
    "supplier_pkg, bom_footprint",
    [
        ("DO-214AA(SMB)", "SMB_L4.6-W3.6-LS5.3-RD"),              # JEDEC 别名
        ("DO-214AC(SMA)", "SMA_L4.3-W2.6-LS5.2-RD"),
        ("SOT-523-3", "SOT-523-3_L1.6-W0.8-P1.00-LS1.6-BR"),
        ("SOT-23", "SOT-23-3_L2.9-W1.3-P1.90-LS2.4-BR"),          # SOT-23 默认 3 脚
        ("SOT-23-5", "SOT-23-5_L2.9-W1.6-P0.95-LS2.8-BL"),
        ("DFN1006-2L", "DFN-SMD_L1.0-W0.6-BI"),
        ("QFN-32", "QFN-32_L5.0-W5.0-P0.50-BL"),
        ("0603", "F0603"),
        ("0402", "led0402-rd"),
        ("0603", "C0603"),
        ("0402", "R0402"),
        ("1008", "ind-smd_l2.5-w2.0_tfm252012alma2r2mtaa"),       # 只写毫米尺寸的电感封装
        ("SMD3215-2P", "crystal-smd_l3.2-w1.5-1"),
        ("SMD2016-4P", "crystal-smd_4p-l2.0-w1.6-bl-2"),
        ("SOIC-8", "SOIC-8_L5.2-W5.2-P1.27-LS7.9-BL"),
        ("SOP-8", "SOIC-8_L5.2-W5.2-P1.27-LS7.9-BL"),             # 常见混用叫法
        ("LQFP-144", "lqfp-144_20.0x20.0x0.5p"),
        ("TSOP-54", "tsop-54_l22.2-w10.2-p0.80-ls11.8-bl"),
        ("TO-252-2", "TO-252-2_L6.6-W6.1-P4.57-LS9.9-BL"),
    ],
)
def test_footprint_compatible_real_world_pairs(supplier_pkg, bom_footprint):
    assert _footprint_compatible(supplier_pkg, bom_footprint) is True


@pytest.mark.parametrize(
    "supplier_pkg, bom_footprint",
    [
        ("0603", "0805"),
        ("0402", "0603"),
        ("SOT-23", "SOT-23-5_L2.9-W1.6-P0.95-LS2.8-BL"),          # 3 脚料挂 5 脚封装
        ("SOT-23-5", "SOT-23-6_L2.9-W1.6-P0.95-LS2.8-BL"),
        ("LQFP-48", "lqfp-64_10x10x0.5p"),
        ("QFN-32", "QFN-40_L5.0-W5.0-P0.40-BL"),
        ("SOD-123", "SMA_L4.3-W2.6-LS5.2-RD"),
        ("SMD3215-2P", "crystal-smd_l3.2-w2.5-4p"),               # 3215 ≠ 3225
        ("SOIC-8", "TSSOP-20_L6.5-W4.4-P0.65-LS6.4-BL"),
    ],
)
def test_footprint_incompatible_real_world_pairs(supplier_pkg, bom_footprint):
    assert _footprint_compatible(supplier_pkg, bom_footprint) is False


@pytest.mark.parametrize(
    "supplier_pkg, bom_footprint",
    [
        ("SMD", "sw-smd_4p-l4.2-w3.3-p2.15-ls5.1"),              # 商城只写 SMD
        ("插件,P=2.54mm", "HDR-TH_40P-P2.54-V-M-R2-C20-S2.54"),   # 只写“插件”
        ("0603", "some-vendor-site-name"),                       # EDA 封装名识别不了
        ("", "0603"),
    ],
)
def test_footprint_unknown_is_not_judged(supplier_pkg, bom_footprint):
    """任何一边识别不了就返回 None（跳过），绝不硬判。"""
    assert _footprint_compatible(supplier_pkg, bom_footprint) is None


def test_package_key_examples():
    assert _package_key("DO-214AA(SMB)") == "smb"
    assert _package_key("DFN1006-2L") == "leadless:2"
    assert _package_key("DFN-SMD_L1.0-W0.6-BI") == "leadless"
    assert _package_key("SMD3215-2P") == "xtal:3.2x1.5"
    assert _package_key("crystal-smd_l3.2-w1.5-1") == "xtal:3.2x1.5"
    assert _package_key("ind-smd_l2.5-w2.0_tfm252012alma2r2mtaa") == "chip:1008"
    assert _package_key("SOT-23-5_L2.9-W1.6-P0.95-LS2.8-BL") == "sot23:5"

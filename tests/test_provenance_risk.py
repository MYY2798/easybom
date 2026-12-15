"""来源追踪、改版风险分级、核对表待确认列的回归测试。"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from easybom import report, report_docx, report_html  # noqa: E402
from easybom.checklist import build_checklist_csv  # noqa: E402
from easybom.diff import RISK_HIGH, RISK_LOW, RISK_MEDIUM, diff_items  # noqa: E402
from easybom.io import load_bom  # noqa: E402
from easybom.model import BomItem  # noqa: E402
from easybom.rules import RULESET_LEVELS, audit_items, ruleset_info  # noqa: E402

PROBLEM = ROOT / "cases" / "problem_board.csv"


def _item(refs, value="10k", footprint="R0603", mpn="RC0603-10K", qty=1.0):
    return BomItem(
        designators=list(refs),
        comment=value,
        value=value,
        footprint=footprint,
        mpn=mpn,
        quantity=qty,
    )


# ---------- 来源追踪 ----------

def test_ruleset_info_counts():
    info = ruleset_info()
    assert "离线 18 条" in info
    assert "供应链 8 条" in info
    # 登记表必须覆盖全部 18 条离线规则，避免新增规则后忘记同步。
    assert len(RULESET_LEVELS) == 18
    assert sum(1 for v in RULESET_LEVELS.values() if v == "Error") == 3


def test_audit_report_has_provenance():
    items = load_bom(PROBLEM)
    issues = audit_items(items)
    text = report.audit_report(items, issues, "problem_board.csv")
    assert "生成时间：" in text
    assert "规则集：EasyBOM v" in text
    assert "模型：" in text


def test_docx_and_html_have_provenance():
    items = load_bom(PROBLEM)
    issues = audit_items(items)
    doc = report_docx.build_audit_docx(items, issues, "problem_board.csv")
    paragraphs = [p.text for p in doc.paragraphs]
    assert any("生成时间" in p for p in paragraphs)
    assert any("规则集" in p for p in paragraphs)
    page = report_html.build_audit_html(items, issues, "problem_board.csv")
    assert "生成时间" in page


# ---------- 改版风险分级 ----------

def test_removed_item_is_high_risk():
    old = [_item(["R1"]), _item(["R2"], value="1k", mpn="RC0603-1K")]
    new = [_item(["R1"])]
    result = diff_items(old, new)
    assert result.risk_counts()[RISK_HIGH] == 1
    assert "删除" in result.risks[0]["reason"]


def test_footprint_change_is_high_risk():
    old = [_item(["R1"])]
    new = [_item(["R1"], footprint="R0805")]
    result = diff_items(old, new)
    assert result.risks[0]["level"] == RISK_HIGH
    assert "封装变化" in result.risks[0]["reason"]


def test_quantity_jump_is_medium_risk():
    old = [_item(["R1"], qty=2.0)]
    new = [_item(["R1"], qty=10.0)]
    result = diff_items(old, new)
    assert result.risks[0]["level"] == RISK_MEDIUM
    assert "数量增加" in result.risks[0]["reason"]


def test_small_quantity_change_has_no_risk():
    # 1 -> 2 这类小改不刷屏：绝对差小于 2 不提示。
    old = [_item(["R1"], qty=1.0)]
    new = [_item(["R1"], qty=2.0)]
    assert diff_items(old, new).risks == []


def test_added_item_is_hint_and_sorted_last():
    old = [_item(["R1"])]
    new = [_item(["R1"], footprint="R0805"), _item(["R9"], value="1k", mpn="RC0603-1K")]
    result = diff_items(old, new)
    levels = [r["level"] for r in result.risks]
    assert levels == [RISK_HIGH, RISK_LOW]
    text = report.diff_report(result, "v1.csv", "v2.csv")
    assert "## 高风险变化" in text
    assert "风险项：" in text


# ---------- 核对表 ----------

def test_checklist_with_issues_lists_pending_rules():
    items = load_bom(PROBLEM)
    issues = audit_items(items)
    csv_text = build_checklist_csv(items, issues)
    header = csv_text.splitlines()[0]
    assert "待确认项" in header and "最高等级" in header and "序号" in header
    assert "建议动作" in header
    # 等级中文化，规则名给中文并在括号内保留键，便于和审计报告对照。
    assert "错误" in csv_text or "警告" in csv_text
    assert any(title in csv_text for title in ("位号重复", "数量非法", "缺少采购信息"))
    # 建议动作要给出可执行指令，而不是空列
    assert any(action in csv_text for action in ("补封装", "补参数值", "核实数量填写"))


def test_checklist_without_issues_keeps_placeholders():
    items = [_item(["R1"])]
    csv_text = build_checklist_csv(items)
    lines = csv_text.splitlines()
    assert "待确认项" in lines[0]
    cells = lines[1].split(",")
    # 14 列：无问题时等级、待确认项、建议动作写占位符，不留空白。
    assert len(cells) == 14
    assert cells[9] == "—" and cells[10] == "—" and cells[11] == "—"


def test_checklist_rule_titles_cover_all_rules():
    from easybom.rules import RULESET_LEVELS, RULE_ACTIONS, RULE_TITLES, SUPPLY_RULE_LEVEL

    # 中文名与建议动作都要覆盖全部 26 条规则，避免核对表出现英文键或空动作。
    for rule in list(RULESET_LEVELS) + list(SUPPLY_RULE_LEVEL):
        assert rule in RULE_TITLES, rule
        assert RULE_ACTIONS.get(rule), rule
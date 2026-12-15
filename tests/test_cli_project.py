"""audit-project 子命令的离线测试。

桥接真实运行需要本机 lceda-pro，测试里用假的 ``load_projects_bom`` 替代，
只验证 CLI 的参数分派、报告落盘位置、失败隔离与返回码。
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from easybom import bridge, cli  # noqa: E402
from easybom.io import load_bom  # noqa: E402

FIXTURE = ROOT / "cases" / "clean_minimal_board.csv"


def _make_fake(evidences_spec, items):
    """构造假的 load_projects_bom，返回 (results, evidences)。

    ``evidences_spec`` 是 [(工程路径, ok, error)] 三元组列表。
    """

    def fake(project_paths, output_dir=None, loader=None):
        results = {}
        evidences = []
        for path, ok, error in evidences_spec:
            record = {
                "projectPath": str(path),
                "ok": ok,
                "itemCount": len(items) if ok else 0,
                "evidence": {"pages": [{"name": "P1"}]} if ok else None,
                "error": error,
            }
            evidences.append(record)
            if ok:
                results[str(path)] = items
        return results, evidences

    return fake


def test_single_project_writes_markdown(tmp_path, monkeypatch, capsys):
    items = load_bom(FIXTURE)
    project = tmp_path / "board.eprj3"
    project.write_text("", encoding="utf-8")
    fake = _make_fake([(project, True, "")], items)
    monkeypatch.setattr(bridge, "load_projects_bom", fake)

    out = tmp_path / "report.md"
    code = cli.main(["audit-project", str(project), "-o", str(out)])

    assert code == 0
    assert out.exists()
    text = out.read_text(encoding="utf-8")
    assert "审计" in text
    # 摘要要能回答“读了哪些工程、多少物料、写到哪”。
    stdout = capsys.readouterr().out
    assert "工程读取摘要" in stdout
    assert "board.eprj3" in stdout
    assert "report.md" in stdout


def test_multiple_projects_write_per_project_files(tmp_path, monkeypatch):
    items = load_bom(FIXTURE)
    p1 = tmp_path / "alpha.eprj3"
    p2 = tmp_path / "beta.eprj3"
    p1.write_text("", encoding="utf-8")
    p2.write_text("", encoding="utf-8")
    fake = _make_fake([(p1, True, ""), (p2, True, "")], items)
    monkeypatch.setattr(bridge, "load_projects_bom", fake)

    out_dir = tmp_path / "reports"
    code = cli.main(["audit-project", str(p1), str(p2), "-o", str(out_dir)])

    assert code == 0
    assert (out_dir / "alpha_audit.md").exists()
    assert (out_dir / "beta_audit.md").exists()


def test_failed_project_is_reported_but_not_blocking(tmp_path, monkeypatch, capsys):
    items = load_bom(FIXTURE)
    good = tmp_path / "good.eprj3"
    bad = tmp_path / "bad.eprj3"
    good.write_text("", encoding="utf-8")
    bad.write_text("", encoding="utf-8")
    fake = _make_fake([(good, True, ""), (bad, False, "工程内没有可读的原理图图页")], items)
    monkeypatch.setattr(bridge, "load_projects_bom", fake)

    code = cli.main(["audit-project", str(good), str(bad), "-o", str(tmp_path / "out")])

    assert code == 0
    stdout = capsys.readouterr().out
    assert "失败 1" in stdout
    assert "工程内没有可读的原理图图页" in stdout


def test_all_projects_failed_returns_nonzero(tmp_path, monkeypatch):
    bad = tmp_path / "bad.eprj3"
    bad.write_text("", encoding="utf-8")
    fake = _make_fake([(bad, False, "EDA 未安装")], [])
    monkeypatch.setattr(bridge, "load_projects_bom", fake)

    code = cli.main(["audit-project", str(bad)])
    assert code == 1


def test_missing_project_path_returns_two(tmp_path):
    code = cli.main(["audit-project", str(tmp_path / "nope.eprj3")])
    assert code == 2
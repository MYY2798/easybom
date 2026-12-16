"""audit-dir 批量审计子命令的离线测试。"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from easybom.batch import audit_directory, collect_bom_files  # noqa: E402
from easybom.cli import main  # noqa: E402
from easybom.io import load_bom  # noqa: E402

CASES = ROOT / "cases"


def test_collect_skips_hidden_and_excel_lock(tmp_path):
    (tmp_path / "a.csv").write_text("位号\nR1\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.csv").write_text("位号\nR2\n", encoding="utf-8")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "c.csv").write_text("位号\nR3\n", encoding="utf-8")
    (tmp_path / "~$lock.xlsx").write_bytes(b"lock")
    (tmp_path / "pages").mkdir()
    (tmp_path / "pages" / "p1.csv").write_text("位号\nU1\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")

    found = [p.relative_to(tmp_path).as_posix() for p in collect_bom_files(tmp_path)]
    assert found == ["a.csv", "sub/b.csv"]


def test_audit_dir_writes_summary_and_details(tmp_path, capsys):
    shutil.copy(CASES / "clean_minimal_board.csv", tmp_path / "clean_minimal_board.csv")
    sub = tmp_path / "board2"
    sub.mkdir()
    shutil.copy(CASES / "problem_board.csv", sub / "problem_board.csv")

    out = tmp_path / "out" / "summary.md"
    details = tmp_path / "details"
    code = main(["audit-dir", str(tmp_path), "-o", str(out), "--details", str(details)])
    assert code == 0

    text = out.read_text(encoding="utf-8")
    assert "# EasyBOM 批量审计汇总" in text
    assert "`clean_minimal_board.csv`" in text
    assert "`board2/problem_board.csv`" in text
    assert "duplicate_designator" in text
    # 汇总口径：2 个文件都读成功
    assert "共 2 个 BOM 文件，成功 2，读取失败 0" in text

    # 单文件报告按相对路径镜像落盘，且不调用模型
    detail = details / "board2" / "problem_board.csv.md"
    assert detail.is_file()
    body = detail.read_text(encoding="utf-8")
    assert "批量模式" in body
    assert "duplicate_designator" in body
    assert (details / "clean_minimal_board.csv.md").is_file()

    captured = capsys.readouterr().out
    assert "批量审计 2 个 BOM：成功 2，读取失败 0" in captured


def test_audit_dir_bad_file_does_not_stop_batch(tmp_path, capsys):
    shutil.copy(CASES / "clean_minimal_board.csv", tmp_path / "ok.csv")
    # 非法字节：utf-8 与 gb18030 都解不开，必须被记为读取失败而不是让整批崩掉
    (tmp_path / "broken.csv").write_bytes(b"\xff\xff\xff\xff")

    out = tmp_path / "summary.md"
    code = main(["audit-dir", str(tmp_path), "-o", str(out)])
    assert code == 1

    text = out.read_text(encoding="utf-8")
    assert "读取失败 1" in text
    assert "## 读取失败的文件" in text
    assert "`broken.csv`" in text
    # 坏文件不影响好文件的审计结果
    assert "`ok.csv`" in text
    assert "UnicodeDecodeError" in text


def test_audit_dir_empty_or_missing_dir(tmp_path, capsys):
    assert main(["audit-dir", str(tmp_path)]) == 2
    assert "没有找到 BOM 文件" in capsys.readouterr().out
    assert main(["audit-dir", str(tmp_path / "nope")]) == 2


def test_audit_dir_report_totals_match_direct_audit(tmp_path):
    shutil.copy(CASES / "problem_board.csv", tmp_path / "problem_board.csv")
    results = audit_directory(tmp_path)
    assert len(results) == 1
    counts = results[0].counts
    assert counts["Error"] > 0
    assert sum(counts.values()) == len(results[0].issues)


def test_gbk_encoded_csv_is_readable(tmp_path):
    """中文 Excel 另存的 GBK CSV 也能读：以前会直接 UnicodeDecodeError。"""
    path = tmp_path / "gbk_board.csv"
    content = (
        "位号,备注,封装,数量,料号,供应商料号\n"
        "R1,10k,0603,1,RC0603FR-0710KL,C25804\n"
        "C1,100nF,0603,1,CL10B104KB8NNNC,C1591\n"
    )
    path.write_bytes(content.encode("gbk"))

    items = load_bom(path)
    assert [it.designators for it in items] == [["R1"], ["C1"]]
    assert items[0].comment == "10k"
    assert items[0].quantity == 1
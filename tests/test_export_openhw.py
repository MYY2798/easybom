"""五板批量导出脚本回归测试。

验证 ``tools/export_openhardware.py`` 的编排：五板原始/缺陷副本产物齐全、
行数与期望一致、索引 JSON/MD 与归并 CSV 生成正确。不启动 EDA、不依赖模型密钥。
"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"

_spec = importlib.util.spec_from_file_location(
    "export_openhardware", TOOLS_DIR / "export_openhardware.py"
)
export_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(export_mod)  # type: ignore[union-attr]


def test_export_all_writes_artifacts_and_index(tmp_path):
    index = export_mod.export_all(tmp_path)

    # 索引结构完整，五板齐全
    assert index["boardCount"] == 5
    assert len(index["boards"]) == 5

    for record in index["boards"]:
        # 原始行数与案例登记的期望种类一致
        assert record["raw"]["itemCount"] == record["expected"]

        raw_art = record["raw"]["artifacts"]
        defect_art = record["defect"]["artifacts"]
        # 原始板：审计报告 + 核对表
        for rel in (raw_art["auditReport"], raw_art["checklistCsv"]):
            path = tmp_path / rel
            assert path.exists() and path.stat().st_size > 0, rel
        # 缺陷副本：审计报告 + 核对表 + 副本 XLSX；manifest 在 defects 目录
        for rel in (defect_art["auditReport"], defect_art["checklistCsv"], defect_art["copyXlsx"]):
            path = tmp_path / rel
            assert path.exists() and path.stat().st_size > 0, rel
        manifest_path = tmp_path / "defects" / record["defect"]["manifest"]
        assert manifest_path.exists(), manifest_path

    # 归并清单 CSV 存在且带表头
    merged_path = tmp_path / index["mergedArtifact"]
    assert merged_path.exists()
    merged_text = merged_path.read_text(encoding="utf-8-sig")
    assert "分类" in merged_text and "位号" in merged_text

    # 索引 JSON 落盘可解析，Markdown 清单含五板标题与平台链接
    index_json = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert index_json["boardCount"] == 5
    index_md = (tmp_path / "index.md").read_text(encoding="utf-8")
    for record in index["boards"]:
        assert record["title"] in index_md
        assert record["url"] in index_md

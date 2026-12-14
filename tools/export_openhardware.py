"""五块开源平台案例板批量导出脚本（可复现，产物落在被忽略的 output/）。

用途
----
对 ``cases/openhardware/`` 下五块分级真实板，批量生成录屏/评审可用的证据产物：

1. 原始板：物料审计报告（Markdown）+ 采购核对表 CSV，并记录行数、Error/Warning/
   Info 计数与命中规则集合；
2. 缺陷副本：调用 ``inject_defects.py`` 在副本上注入可控缺陷，再出副本审计报告与
   核对表，记录副本计数与注入 manifest；
3. 五板归并清单 CSV；
4. 一份机器可读 ``index.json`` 与一份人读 ``index.md`` 产物清单，逐板登记来源链接、
   器件数、审计分级与产物路径。

边界
----
- 原始 XLSX 不被回写；缺陷只发生在脚本生成的副本上；
- 产物默认写入 ``output/openhardware/``（已被 .gitignore 忽略），仓库只保留本脚本与
  原始案例，保证可复现；
- 审计报告内的模型解读走适配器回退：未配置密钥或调用失败时用本地规则摘要，不阻断导出。

用法
----
    python tools/export_openhardware.py
    python tools/export_openhardware.py --out output/openhardware
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

# 允许直接以脚本方式运行：把仓库根加入导入路径，以便 import easybom 包。
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from easybom.checklist import build_checklist_csv  # noqa: E402
from easybom.io import load_bom  # noqa: E402
from easybom.report import audit_report  # noqa: E402
from easybom.rules import audit_items, summarize_issues  # noqa: E402
from easybom.summary import build_merge_csv, merge_items  # noqa: E402

CASES_DIR = ROOT / "cases" / "openhardware"
TOOLS_DIR = ROOT / "tools"

# 五板元数据：文件名、期望物料种类、工程名、平台来源链接（与案例 README 一致）。
BOARDS: List[Dict[str, Any]] = [
    {
        "file": "board1_16_bluetooth_ai_robot.xlsx",
        "expected": 16,
        "title": "立创蓝牙模组插件版小智 AI 机器人",
        "url": "https://oshwhub.com/li-chuang-kai-fa-ban/ji-yu-li-chuang-kai-yuan-lan-ya-mo-zu-de-xiao-zhi-ai-dui-hua-ji-qi-ren",
    },
    {
        "file": "board2_76_taishan1f_core.xlsx",
        "expected": 76,
        "title": "泰山派 RK3566-1F 金手指核心板",
        "url": "https://oshwhub.com/li-chuang-kai-fa-ban/tai-shan-pai-1f-jin-shou-zhi-he-xin-ban",
    },
    {
        "file": "board3_132_lushan_k230.xlsx",
        "expected": 132,
        "title": "庐山派 K230-CanMV 开发板",
        "url": "https://oshwhub.com/li-chuang-kai-fa-ban/li-chuang-lu-shan-pai-k230-canmv-kai-fa-ban",
    },
    {
        "file": "board4_193_taishan3m_rk3576.xlsx",
        "expected": 193,
        "title": "泰山派 3M（RK3576）开发板",
        "url": "https://oshwhub.com/li-chuang-kai-fa-ban/project_gzzvrwqn",
    },
    {
        "file": "board5_317_x86_mainboard.xlsx",
        "expected": 317,
        "title": "X86 架构 PC 电脑主板",
        "url": "https://oshwhub.com/oshwhub/dian-nao-zhu-ban",
    },
]


def _load_injector():
    """按文件路径加载注入器模块，避免 tools 目录作为包被导入。"""
    spec = importlib.util.spec_from_file_location(
        "inject_defects", TOOLS_DIR / "inject_defects.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _audit_summary(items: List[Any]) -> Dict[str, Any]:
    """跑规则审计，返回行数、分级计数、命中规则集合（不落问题明细到索引）。"""
    issues = audit_items(items)
    counts = summarize_issues(issues)
    rules = sorted({issue.rule for issue in issues})
    return {"itemCount": len(items), "counts": counts, "rules": rules, "_issues": issues}


def _write_text(path: Path, text: str) -> None:
    """写 UTF-8 文本，自动创建父目录。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _rel(path: Path, root: Path) -> str:
    """产物相对路径，便于清单中引用。"""
    return path.relative_to(root).as_posix()


def process_board(
    board: Dict[str, Any],
    out_root: Path,
    defects_dir: Path,
    injector,
) -> Dict[str, Any]:
    """处理单块板：导出原始板与缺陷副本的报告/核对表，返回登记记录。"""
    source = CASES_DIR / board["file"]
    stem = source.stem

    # ---- 原始板审计与核对表 ----
    raw_items = load_bom(source)
    raw_summary = _audit_summary(raw_items)
    raw_dir = out_root / "raw"
    raw_audit = raw_dir / f"{stem}_audit.md"
    raw_checklist = raw_dir / f"{stem}_checklist.csv"
    _write_text(raw_audit, audit_report(raw_items, raw_summary["_issues"], source.name))
    _write_text(raw_checklist, build_checklist_csv(raw_items))

    record: Dict[str, Any] = {
        "file": board["file"],
        "title": board["title"],
        "url": board["url"],
        "expected": board["expected"],
        "raw": {
            "itemCount": raw_summary["itemCount"],
            "counts": raw_summary["counts"],
            "rules": raw_summary["rules"],
            "artifacts": {
                "auditReport": _rel(raw_audit, out_root),
                "checklistCsv": _rel(raw_checklist, out_root),
            },
        },
    }

    # ---- 缺陷副本：注入 -> 审计 -> 核对表 ----
    manifest = injector.inject(source, defects_dir)
    copy = defects_dir / manifest["output_xlsx"]
    defect_items = load_bom(copy)
    defect_summary = _audit_summary(defect_items)
    defect_dir = out_root / "defects"
    defect_audit = defect_dir / f"{stem}_audit.md"
    defect_checklist = defect_dir / f"{stem}_checklist.csv"
    _write_text(defect_audit, audit_report(defect_items, defect_summary["_issues"], copy.name))
    _write_text(defect_checklist, build_checklist_csv(defect_items))

    record["defect"] = {
        "itemCount": defect_summary["itemCount"],
        "counts": defect_summary["counts"],
        "rules": defect_summary["rules"],
        "manifest": manifest["output_xlsx"].replace(".xlsx", ".manifest.json"),
        "artifacts": {
            "auditReport": _rel(defect_audit, out_root),
            "checklistCsv": _rel(defect_checklist, out_root),
            "copyXlsx": _rel(copy, out_root),
        },
    }
    return record, raw_items


def render_index_md(records: List[Dict[str, Any]], merged_rel: str) -> str:
    """生成人读 Markdown 产物清单。"""
    lines = [
        "# 五块开源案例板批量产物清单",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 五板归并清单：`{merged_rel}`",
        "",
        "| 板 | 工程 | 来源 | 原始行数 | 原始 E/W/I | 副本行数 | 副本 E/W/I | 产物 |",
        "|---|---|---|---:|---|---:|---|---|",
    ]
    for record in records:
        raw, defect = record["raw"], record["defect"]
        rc = raw["counts"]
        dc = defect["counts"]
        audit = record["raw"]["artifacts"]["auditReport"]
        lines.append(
            f"| {record['expected']} | {record['title']} | [链接]({record['url']}) | "
            f"{raw['itemCount']} | {rc['Error']}/{rc['Warning']}/{rc['Info']} | "
            f"{defect['itemCount']} | {dc['Error']}/{dc['Warning']}/{dc['Info']} | "
            f"[原始报告]({audit}) |"
        )
    lines.append("")
    lines.append("## 命中规则对照")
    for record in records:
        lines.append(f"- **{record['title']}**：原始 {', '.join(record['raw']['rules']) or '无'}；"
                     f"副本 {', '.join(record['defect']['rules']) or '无'}")
    return "\n".join(lines) + "\n"


def export_all(out_root: Path) -> Dict[str, Any]:
    """批量处理五块板并写出全部产物与索引，返回索引字典。"""
    injector = _load_injector()
    defects_dir = out_root / "defects"

    records: List[Dict[str, Any]] = []
    all_items: List[Any] = []
    for board in BOARDS:
        record, raw_items = process_board(board, out_root, defects_dir, injector)
        records.append(record)
        all_items.extend(raw_items)

    # 五板原始归并清单
    merged = merge_items(all_items)
    merged_csv = out_root / "merged_all.csv"
    _write_text(merged_csv, build_merge_csv(merged))

    index = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "boardCount": len(records),
        "mergedArtifact": _rel(merged_csv, out_root),
        "boards": records,
    }
    _write_text(out_root / "index.json", json.dumps(index, ensure_ascii=False, indent=2))
    _write_text(out_root / "index.md", render_index_md(records, index["mergedArtifact"]))
    return index


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="批量导出五块开源案例板产物")
    parser.add_argument("--out", default=str(ROOT / "output" / "openhardware"),
                        help="产物输出目录（默认 output/openhardware）")
    args = parser.parse_args(argv)

    index = export_all(Path(args.out))
    print(f"已处理 {index['boardCount']} 块板，产物目录：{args.out}")
    for record in index["boards"]:
        rc, dc = record["raw"]["counts"], record["defect"]["counts"]
        print(
            f"  {record['expected']:>3} 种 {record['title']}："
            f"原始 {rc['Error']}/{rc['Warning']}/{rc['Info']}，"
            f"副本 {dc['Error']}/{dc['Warning']}/{dc['Info']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

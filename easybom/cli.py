"""EasyBOM 命令行入口。"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import List, Sequence

from .checklist import build_checklist_csv
from .diff import diff_items
from .io import load_bom
from .report import audit_report, diff_report, merge_report
from . import report_docx, report_html
from .rules import audit_items
from .supplier import open_provider, collect_part_numbers
from .summary import build_merge_csv, merge_items


def _write_output(content: str, output: str | None) -> None:
    """把纯文本报告写出；未指定路径时打印到终端。"""
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(content, encoding="utf-8")
    else:
        print(content)


def _write_report(md_text: str, doc_builder, output: str | None, html_builder=None) -> None:
    """按输出路径扩展名分派：.docx 生成 Word，.html 生成 HTML，其余写 Markdown 文本。

    ``doc_builder`` 是无参可调用对象，返回组装好的 Document；``html_builder``
    返回完整 HTML 字符串；二者仅在对应后缀时才调用，避免无该输出时额外构造。
    """
    if output:
        suffix = Path(output).suffix.lower()
        if suffix == ".docx":
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            doc_builder().save(output)
            return
        if suffix == ".html" and html_builder is not None:
            Path(output).parent.mkdir(parents=True, exist_ok=True)
            Path(output).write_text(html_builder(), encoding="utf-8")
            return
    _write_output(md_text, output)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="easybom", description="硬件工程物料与改版审计助手")
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit = subparsers.add_parser("audit", help="审计单个 BOM 文件")
    audit.add_argument("bom", help="BOM CSV/XLSX 文件")
    audit.add_argument("-o", "--output", help="报告输出路径，默认打印到终端")
    audit.add_argument(
        "--catalog",
        help="供应链目录 JSON（可选）；不传则只跑离线规则，不做在线核对",
    )

    merge = subparsers.add_parser("merge", help="多板 BOM 归并汇总")
    merge.add_argument("boms", nargs="+", help="多个 BOM CSV/XLSX 文件")
    merge.add_argument("-o", "--output", help="报告输出路径")

    diff = subparsers.add_parser("diff", help="两版 BOM 对比")
    diff.add_argument("old", help="旧版 BOM")
    diff.add_argument("new", help="新版 BOM")
    diff.add_argument("-o", "--output", help="报告输出路径")

    checklist = subparsers.add_parser("checklist", help="导出采购核对表 CSV")
    checklist.add_argument("bom", help="BOM CSV/XLSX 文件")
    checklist.add_argument("-o", "--output", help="CSV 输出路径")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "audit":
        items = load_bom(args.bom)
        # 供应链数据源默认关闭（NullProvider）；传 --catalog 才做在线/离线核对。
        provider = open_provider(getattr(args, "catalog", None))
        issues = audit_items(items, provider=provider)
        source_name = Path(args.bom).name
        supply_status = provider.status_line(len(collect_part_numbers(items)))
        _write_report(
            audit_report(items, issues, source_name, supply_status),
            lambda: report_docx.build_audit_docx(items, issues, source_name, supply_status),
            args.output,
            html_builder=lambda: report_html.build_audit_html(items, issues, source_name, supply_status),
        )
        return 0

    if args.command == "merge":
        items: List = []
        source_files: List[str] = []
        for bom in args.boms:
            loaded = load_bom(bom)
            items.extend(loaded)
            source_files.append(Path(bom).name)
        merged = merge_items(items)
        # 输出后缀为 .csv 时导出归并清单表格，其余仍出报告（Markdown / Word）。
        if args.output and Path(args.output).suffix.lower() == ".csv":
            _write_output(build_merge_csv(merged), args.output)
        else:
            _write_report(
                merge_report(merged, source_files),
                lambda: report_docx.build_merge_docx(merged, source_files),
                args.output,
                html_builder=lambda: report_html.build_merge_html(merged, source_files),
            )
        return 0

    if args.command == "diff":
        old_items = load_bom(args.old)
        new_items = load_bom(args.new)
        result = diff_items(old_items, new_items)
        old_name, new_name = Path(args.old).name, Path(args.new).name
        _write_report(
            diff_report(result, old_name, new_name),
            lambda: report_docx.build_diff_docx(result, old_name, new_name),
            args.output,
            html_builder=lambda: report_html.build_diff_html(result, old_name, new_name),
        )
        return 0

    if args.command == "checklist":
        items = load_bom(args.bom)
        _write_output(build_checklist_csv(items), args.output)
        return 0

    parser.error("未知命令")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

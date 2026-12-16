"""批量审计一个目录里的全部 BOM（CSV / XLSX）。

面向两类常见场景：

- 从 EDA 按板导出后，一个目录里躺着十几块板的 CSV，想一眼看出哪块板问题最多；
- 一次拿到几十个开源工程 / 多个供应商发来的 BOM，先做一遍离线体检。

复用单文件审计的全部离线规则，只做「扫描 → 逐文件审计 → 汇总」，
**不调用大模型**（批量场景下逐文件调模型既慢又费钱，需要模型复核时对
单文件用 ``easybom audit`` / 审计台）。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from .io import load_bom
from .model import BomItem
from .rules import AuditIssue, audit_items, group_issues, rule_action, rule_title, ruleset_info
from .supplier import SupplierProvider

BOM_SUFFIXES = {".csv", ".xlsx", ".xlsm"}


@dataclass
class FileAudit:
    """一个 BOM 文件的审计结果（或读取失败记录）。"""

    rel_path: str                                  # 相对扫描根的路径（统一用 /）
    path: Path                                     # 绝对路径，便于回读
    items: List[BomItem] = field(default_factory=list)
    issues: List[AuditIssue] = field(default_factory=list)
    read_error: str = ""                           # 非空表示该文件没审成

    @property
    def ok(self) -> bool:
        return not self.read_error

    @property
    def counts(self) -> Dict[str, int]:
        return {
            "Error": sum(i.level == "Error" for i in self.issues),
            "Warning": sum(i.level == "Warning" for i in self.issues),
            "Info": sum(i.level == "Info" for i in self.issues),
        }

    @property
    def rule_counter(self) -> Counter:
        return Counter(i.rule for i in self.issues)


def collect_bom_files(root: Path) -> List[Path]:
    """递归收集目录下的 BOM 文件：跳过隐藏文件/目录和 Excel 的 ``~$`` 临时锁文件。"""
    found: List[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in BOM_SUFFIXES:
            continue
        rel_parts = path.relative_to(root).parts
        if any(part.startswith(".") for part in rel_parts):
            continue
        # 桥接导出会把「逐页」中间表放在 pages/ 下：那是同一块板的拆分，不是独立 BOM，
        # 同目录的统一 BOM（或 *_boards/ 下的按板 BOM）才是审计对象，跳过避免重复计数。
        if any(part.lower() == "pages" for part in rel_parts[:-1]):
            continue
        if path.name.startswith("~$"):
            continue
        found.append(path)
    return sorted(found, key=lambda p: p.relative_to(root).as_posix().lower())


def audit_directory(root: Path, provider: SupplierProvider | None = None) -> List[FileAudit]:
    """逐个文件跑离线审计；单个文件读不了只记下原因，不打断整批。"""
    results: List[FileAudit] = []
    for path in collect_bom_files(root):
        rel = path.relative_to(root).as_posix()
        try:
            items = load_bom(path)
        except Exception as exc:  # noqa: BLE001 - 单个坏文件不该中断整批
            results.append(FileAudit(rel_path=rel, path=path,
                                     read_error=f"{type(exc).__name__}: {exc}"))
            continue
        results.append(FileAudit(rel_path=rel, path=path, items=items,
                                 issues=audit_items(items, provider=provider)))
    return results


def _top_rules(counter: Counter, limit: int = 2) -> str:
    """一行里只放最值得看的一两条规则，完整分布放在下方排行表。"""
    if not counter:
        return "—"
    parts = [f"{rule}×{count}" for rule, count in counter.most_common(limit)]
    if len(counter) > limit:
        parts.append(f"等 {len(counter)} 类")
    return "、".join(parts)


def batch_report(results: List[FileAudit], root: Path) -> str:
    """把逐文件结果整理成一张 Markdown 汇总表 + 规则命中排行 + 失败清单。"""
    ok_rows = [r for r in results if r.ok]
    failed = [r for r in results if not r.ok]

    total_items = sum(len(r.items) for r in ok_rows)
    total_counts = Counter()
    for r in ok_rows:
        total_counts.update(r.counts)

    rule_rows = Counter()
    rule_files: Dict[str, int] = {}
    rule_level: Dict[str, str] = {}
    for r in ok_rows:
        for rule, count in r.rule_counter.items():
            rule_rows[rule] += count
            rule_files[rule] = rule_files.get(rule, 0) + 1
        for issue in r.issues:
            rule_level.setdefault(issue.rule, issue.level)

    lines = [
        "# EasyBOM 批量审计汇总",
        "",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 规则集：EasyBOM {ruleset_info()}",
        f"- 扫描目录：`{root}`（共 {len(results)} 个 BOM 文件，成功 {len(ok_rows)}，读取失败 {len(failed)}）",
        f"- 物料行合计：{total_items}",
        f"- 问题合计：Error {total_counts['Error']}，Warning {total_counts['Warning']}，Info {total_counts['Info']}",
        "- 说明：批量模式只跑离线规则、不调用模型；需要模型复核时对单文件用 `easybom audit` 或审计台。",
        "",
        "## 逐文件汇总",
        "",
        "| 文件 | 物料行 | Error | Warning | Info | 主要问题 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in ok_rows:
        c = r.counts
        lines.append(
            f"| `{r.rel_path}` | {len(r.items)} | {c['Error']} | {c['Warning']} | "
            f"{c['Info']} | {_top_rules(r.rule_counter)} |"
        )
    if not ok_rows:
        lines.append("| （没有可审计的 BOM 文件） | — | — | — | — | — |")

    lines += [
        "",
        "## 规则命中排行",
        "",
        "| 规则 | 名称 | 级别 | 命中条数 | 涉及文件数 | 建议动作 |",
        "| --- | --- | --- | ---: | ---: | --- |",
    ]
    if rule_rows:
        for rule, count in rule_rows.most_common():
            lines.append(
                f"| `{rule}` | {rule_title(rule)} | {rule_level.get(rule, '—')} | "
                f"{count} | {rule_files[rule]} | {rule_action(rule) or '—'} |"
            )
    else:
        lines.append("| — | — | — | — | — | — |")

    if failed:
        lines += ["", "## 读取失败的文件", ""]
        for r in failed:
            lines.append(f"- `{r.rel_path}`：{r.read_error}")
    lines.append("")
    return "\n".join(lines)


def single_file_report(result: FileAudit) -> str:
    """为 ``--details`` 生成单文件的离线审计报告（不含模型段）。"""
    c = result.counts
    lines = [
        "# EasyBOM 物料审计报告（批量模式）",
        "",
        f"- 工程/BOM：`{result.rel_path}`",
        f"- 物料行数：{len(result.items)}",
        f"- Error：{c['Error']}，Warning：{c['Warning']}，Info：{c['Info']}",
        f"- 规则集：EasyBOM {ruleset_info()}",
        f"- 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "- 模型：未调用（批量模式只跑离线规则）",
        "",
    ]
    if not result.issues:
        lines.append("## 审计结果")
        lines.append("未发现规则命中的问题，仍建议人工复核关键料号与封装。")
        return "\n".join(lines) + "\n"

    lines.append("## 问题清单")
    for group in group_issues(result.issues):
        refs = ", ".join(group.designators) or "—"
        lines.append(f"### [{group.level}] {group.rule}（{group.count} 条）")
        lines.append(f"- 位号：{refs}")
        lines.append(f"- 问题：{group.messages[0]}")
        if len(group.messages) > 1:
            lines.append(f"- 另有 {len(group.messages) - 1} 条同类问题，详见汇总表或单文件审计报告。")
        lines.append(f"- 规则兜底建议：{group.suggestion}")
        lines.append("")
    return "\n".join(lines)
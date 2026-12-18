"""EasyBOM 命令行入口。"""
from __future__ import annotations

import argparse
import sys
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

CONSISTENCY_PROFILE_CHOICES = ("personal", "strict", "smt", "production")
PREFLIGHT_PROFILE_CHOICES = ("personal", "smt", "strict", "batch", "offline")


def _add_supply_args(parser: argparse.ArgumentParser, catalog_help: str) -> None:
    """供应链数据源二选一：--catalog 本地 JSON 目录（离线），--lcsc 立创商城实时查询。"""
    parser.add_argument("--catalog", help=catalog_help)
    parser.add_argument(
        "--lcsc",
        action="store_true",
        help="联网实时核对立创商城库存/价格/生命周期/替代料等（免账号；结果本机缓存 24 小时，匿名额度用完会自动停查并保留进度）",
    )


def _lcsc_progress(done: int, total: int, part: str) -> None:
    """料号较多时在 stderr 刷进度，避免大工程看起来像卡住；小 BOM 不刷屏。"""
    if total >= 20 and (done % 10 == 0 or done >= total):
        end = "\n" if done >= total else ""
        print(
            f"\r[EasyBOM] 立创商城查询 {done}/{total}（当前 {part}）   ",
            end=end,
            file=sys.stderr,
            flush=True,
        )


def _open_provider(args: argparse.Namespace):
    """按命令行参数选供应链数据源：--lcsc 优先，其次 --catalog，都没有则关闭（NullProvider）。"""
    if getattr(args, "lcsc", False):
        if getattr(args, "catalog", None):
            print("[EasyBOM] 同时传了 --lcsc 与 --catalog，本次以 --lcsc 为准。", file=sys.stderr)
        from .lcsc import LcscProvider

        return LcscProvider(progress=_lcsc_progress)
    return open_provider(getattr(args, "catalog", None))


def _close_provider(provider) -> None:
    """结束查询：立创数据源会把本机缓存落盘（NullProvider/CatalogProvider 的 close 为空操作）。"""
    close = getattr(provider, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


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


def _bridge_summary_lines(evidences: List[dict], written: List[tuple[str, str]]) -> str:
    """把桥接证据整理成终端摘要，回答“读了哪些工程、多少物料、写到哪、失败为什么”。

    ``evidences`` 来自 :func:`easybom.bridge.load_projects_bom`，逐工程记录
    ``projectPath`` / ``ok`` / ``itemCount`` / ``evidence`` / ``error``；``written``
    是 (工程路径, 报告路径) 二元组，未落盘时报告路径为“终端”。
    """
    ok_count = sum(1 for e in evidences if e.get("ok"))
    lines = [
        "# 工程读取摘要",
        "",
        f"- 工程总数：{len(evidences)}，成功 {ok_count}，失败 {len(evidences) - ok_count}",
        "",
        "| 工程 | 状态 | 物料数 | 图页数 | 报告 | 说明 |",
        "|---|---|---:|---:|---|---|",
    ]
    report_map = dict(written)
    for ev in evidences:
        path = ev.get("projectPath", "")
        # 图页数取证据里的 pages 长度；失败工程没有图页，显示 “—”。
        inner = ev.get("evidence") or {}
        pages = len(inner.get("pages") or []) if ev.get("ok") else None
        status = "成功" if ev.get("ok") else "失败"
        note = ev.get("error") or ""
        lines.append(
            "| `{}` | {} | {} | {} | {} | {} |".format(
                Path(path).name or path,
                status,
                ev.get("itemCount", 0) if ev.get("ok") else "—",
                pages if pages is not None else "—",
                report_map.get(path, "终端"),
                note.replace("|", "/") if note else "—",
            )
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="easybom", description="硬件工程物料与改版审计助手")
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit = subparsers.add_parser("audit", help="审计单个 BOM 文件")
    audit.add_argument("bom", help="BOM CSV/XLSX 文件")
    audit.add_argument("-o", "--output", help="报告输出路径，默认打印到终端")
    audit.add_argument("--rule-pack", help="可选规则包：内置 strict 或自定义 JSON 文件路径")
    _add_supply_args(audit, "供应链目录 JSON（可选）；不传则只跑离线规则，不做在线核对")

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
    _add_supply_args(checklist, "供应链目录 JSON（可选）；传了才把供应链规则并入待确认项")

    # 批量审计：一个目录里的全部 BOM 一次性体检，出一张汇总表。
    audit_dir = subparsers.add_parser(
        "audit-dir", help="批量审计目录下的全部 BOM（CSV/XLSX），出汇总表"
    )
    audit_dir.add_argument("directory", help="BOM 所在目录（递归扫描 .csv / .xlsx）")
    audit_dir.add_argument("-o", "--output", help="汇总报告输出路径，默认打印到终端")
    audit_dir.add_argument(
        "--details",
        help="把每个文件的离线审计报告写到该目录（可选，按相对路径镜像）",
    )
    _add_supply_args(audit_dir, "供应链目录 JSON（可选）；不传则只跑离线规则")

    # 从嘉立创 EDA 工程（.eprj3）直接审计：桥接导出 BOM 后复用 audit 流程。
    project = subparsers.add_parser(
        "audit-project", help="从嘉立创 EDA 工程（.eprj3）直接审计"
    )
    project.add_argument("projects", nargs="+", help="一个或多个 .eprj3 工程路径")
    project.add_argument(
        "-o",
        "--output",
        help="报告输出路径；单个工程写该文件，多个工程视作目录并逐工程写入",
    )
    project.add_argument(
        "--format",
        default="md",
        choices=["md", "docx", "html"],
        help="多工程输出时的报告格式，默认 md",
    )
    _add_supply_args(project, "供应链目录 JSON（可选）；不传则只跑离线规则")
    project.add_argument(
        "--bom-dir",
        help="桥接导出的中间 BOM CSV 目录，默认 output/.bridge",
    )
    project.add_argument(
        "--headless",
        action="store_true",
        help="以无窗口方式启动 EDA；需要观察界面时不要加",
    )

    # 可视化审计台：本机起服务，浏览器/EDA 扩展的 iframe 打开同一张表。
    serve = subparsers.add_parser("serve", help="启动可视化审计页面（本机 HTTP 服务）")
    serve.add_argument("--host", default="127.0.0.1", help="监听地址，默认只监听本机")
    serve.add_argument("--port", type=int, default=8787, help="端口，默认 8787")
    serve.add_argument(
        "--no-open",
        action="store_true",
        help="启动后不自动打开浏览器（服务端/扩展调试时用）",
    )

    # 静态审计页：把结果内联进单文件 HTML，双击就能看，也能直接发给别人。
    render = subparsers.add_parser("render", help="把一个 BOM 渲染成可分享的静态审计页面")
    render.add_argument("bom", help="BOM CSV/XLSX 文件")
    render.add_argument("-o", "--output", help="输出 HTML 路径，默认 <bom>.audit.html")
    render.add_argument("--ai", action="store_true", help="同时写入模型复核（需配置密钥）")

    # 一键修复建议：按审计结果自动修可确定的字段，导出修订 BOM（不改 EDA 工程）
    fix = subparsers.add_parser("fix", help="生成修复建议并导出应用自动修订后的 BOM")
    fix.add_argument("bom", help="BOM CSV/XLSX 文件")
    fix.add_argument("-o", "--output", help="修订 BOM 输出路径（默认 <bom>.fixed.csv）")
    fix.add_argument("--rule-pack", help="可选规则包：内置 strict 或自定义 JSON 路径")
    fix.add_argument("--record", help="可选：把修改记录（JSON，含前后值/规则/行号）写到该路径")
    fix.add_argument("--preview", action="store_true", help="只打印修复预览（可选后写 before/after），不导出修订 BOM")
    fix.add_argument("--plan", help="把修复计划 JSON 写到该路径（可配合 --preview 先让工程师选择）")
    fix.add_argument("--apply-plan", help="按已有修复计划 JSON 应用修改（可配合 --select 只应用勾选项）")
    fix.add_argument("--select", default="", help="只应用指定 changeId，逗号分隔，例如 CH-001,CH-003")
    fix.add_argument("--force", action="store_true", help="源 BOM 与修复计划记录不一致时仍强制应用")
    undo = subparsers.add_parser("undo", help="按修改记录安全撤销修订 BOM（冲突项不覆盖人工修改）")
    undo.add_argument("--record", required=True, help="fix --record 生成的修改记录 JSON")
    undo.add_argument("--input", required=True, help="修订后的 BOM CSV/XLSX（原文件不会改写）")
    undo.add_argument("-o", "--output", help="恢复 BOM 输出路径（默认 <input>.restored.csv）")
    undo.add_argument("--json", action="store_true", help="以 JSON 输出撤销结果摘要")

    # 环境诊断：安装包用户/排障时检查运行环境、资源、配置目录与本地服务状态
    doctor = subparsers.add_parser("doctor", help="环境自诊断（规则资源、配置目录、BOM/CPL 解析、本地服务）")
    doctor.add_argument("--json", action="store_true", help="以 JSON 输出诊断结果")
    doctor.add_argument("--service-url", default="", help="要探测的本地服务地址，默认 http://127.0.0.1:8787")

    # 整机 BOM：产品清单 JSON → 多板 + 结构件/线材/包装合并
    product = subparsers.add_parser("product", help="按产品清单合成整机 BOM（多板 + 外购件 + 配置变体）")
    product.add_argument("manifest", help="产品清单 JSON 文件")
    product.add_argument("--variant", default="", help="只包含指定配置变体的条目（省略则包含全部）")
    product.add_argument("-o", "--output", help="输出路径：.csv 为整机物料表，其余为 Markdown 汇总")

    # CI 门禁：按 Error/Warning 阈值返回退出码，可忽略已接受规则并推送 webhook 摘要
    gate = subparsers.add_parser("gate", help="BOM 门禁：按级别阈值返回退出码，适合放进 CI/提交前检查")
    gate.add_argument("boms", nargs="+", help="一个或多个 BOM CSV/XLSX 文件")
    gate.add_argument("--fail-level", default="error", choices=["error", "warning", "info", "none"],
                      help="达到该级别即判失败，默认 error；none 只报告不拦截")
    gate.add_argument("--ignore-rule", action="append", default=[], metavar="RULE",
                      help="忽略指定规则键或中文规则名（可重复传）：只放行不阻塞，仍计入统计")
    gate.add_argument("--rule-pack", help="可选规则包：内置 strict 或自定义 JSON 路径")
    gate.add_argument("--json", action="store_true", help="以 JSON 输出门禁结果，便于 CI 机器读取")
    gate.add_argument("-o", "--output", help="把 Markdown 摘要写到文件（默认打印）")
    gate.add_argument("--webhook", help="把摘要 POST 到飞书/钉钉/企业微信/自建 webhook")
    gate.add_argument("--title", default="EasyBOM 门禁", help="webhook 标题")
    _add_supply_args(gate, "供应链目录 JSON（可选）；不传则只跑离线规则")

    # BOM ↔ 贴片坐标一致性：核对位号、应贴/DNP、坐标字段与封装，辅助发现生产文件漏导出/多贴
    cpl = subparsers.add_parser(
        "cpl-check", aliases=["cpl"],
        help="BOM 与贴片坐标文件（CPL）一致性检查：位号、应贴/DNP、坐标/角度/层别、封装",
    )
    cpl.add_argument("bom", help="BOM CSV/XLSX 文件")
    cpl.add_argument("cpl", help="贴片坐标文件 CSV/XLSX（需含位号、X、Y 列）")
    cpl.add_argument("--snapshot", help="可选：project-snapshot 导出的工程快照 JSON；提供后追加快照↔CPL 坐标/旋转/层别校验")
    cpl.add_argument("-o", "--output", help="输出路径：.json 输出结构化结果，其余输出 Markdown（默认打印）")
    cpl.add_argument("--strict", action="store_true", help="存在 Error 时返回退出码 1，便于 CI 门禁")

    # v0.6.2 工程实例快照与统一实例索引
    snap = subparsers.add_parser("project-snapshot", help="从嘉立创 EDA 工程只读导出器件实例快照（原理图 + PCB）")
    snap.add_argument("project", help=".eprj3 工程路径")
    snap.add_argument("-o", "--output", required=True, help="快照 JSON 输出路径")
    snap.add_argument("--headless", action="store_true", help="以无窗口方式启动 EDA（默认开启）")
    snap.add_argument("--no-pcb", action="store_true", help="不采集 PCB 器件，只采原理图")
    snap.add_argument("--variant", default="STANDARD", help="装配变体标记，默认 STANDARD")
    snap.add_argument("--evidence", help="可选：把桥接采集证据 JSON 另存到该路径")

    inst = subparsers.add_parser("instances", help="把 BOM 与工程快照关联为统一元器件实例索引 JSON")
    inst.add_argument("bom", help="BOM CSV/XLSX 文件")
    inst.add_argument("--snapshot", help="可选：project-snapshot 导出的工程快照 JSON")
    inst.add_argument("--cpl", help="可选：贴片坐标文件 CSV/XLSX")
    inst.add_argument("--project-id", default="", help="可选：工程 ID（快照缺失时使用）")
    inst.add_argument("--variant", default="", help="可选：装配变体")
    inst.add_argument("-o", "--output", help="实例索引 JSON 输出路径；省略则打印摘要")
    inst.add_argument("--json", action="store_true", help="在终端输出完整 JSON")

    # v0.6.3 多源工程一致性：原理图 / PCB / BOM / CPL / 采购目录联合检查
    cons = subparsers.add_parser(
        "consistency",
        help="多源工程一致性联合检查（原理图/PCB/BOM/CPL/采购目录，15 条跨源规则与一致性矩阵）",
    )
    cons.add_argument("bom", help="BOM CSV/XLSX 文件")
    cons.add_argument("--snapshot", help="project-snapshot 导出的工程快照 JSON（含原理图与 PCB 器件）")
    cons.add_argument("--pcb", help="PCB 元件导出清单 CSV/XLSX（没有工程快照时使用）")
    cons.add_argument("--cpl", help="贴片坐标文件 CSV/XLSX")
    cons.add_argument("--catalog", help="采购参数目录 JSON/CSV/XLSX（可选，用于采购核对列）")
    cons.add_argument("--meta", help="来源元数据 JSON（variant/revision/generatedAt/snapshotDigest）")
    cons.add_argument("--profile", default="strict", choices=list(CONSISTENCY_PROFILE_CHOICES),
                      help="分级检查模板：personal(个人打样)/strict(工程严格)/smt(SMT 批量)/production(完整生产)")
    cons.add_argument("--variant", default="", help="覆盖/补充装配变体（如 STANDARD、ALT）")
    cons.add_argument("--revision", default="", help="覆盖/补充生产修订号（如 REV-A）")
    cons.add_argument("-o", "--output", help="报告输出路径（.md / .html / .json），默认打印 Markdown")
    cons.add_argument("--json", action="store_true", help="以 JSON 输出完整联合检查结果")
    cons.add_argument("--strict", action="store_true",
                      help="结论为 BLOCKED 或 INCOMPLETE 时返回退出码 1，便于 CI 门禁")

    # v0.6.4 打样前一键检查：汇总 BOM 审计、采购核对、多源一致性与供应链/估算
    pre = subparsers.add_parser(
        "preflight",
        help="打样前一键检查（交付状态 PASS/REVIEW/BLOCKED/INCOMPLETE + 分场景模板 + 检查清单）",
    )
    pre.add_argument("bom", help="BOM CSV/XLSX 文件")
    pre.add_argument("--snapshot", help="project-snapshot 导出的工程快照 JSON")
    pre.add_argument("--pcb", help="PCB 元件导出清单 CSV/XLSX（没有工程快照时使用）")
    pre.add_argument("--cpl", help="贴片坐标文件 CSV/XLSX")
    pre.add_argument("--catalog", help="采购参数目录 JSON/CSV/XLSX（用于参数真实性核对）")
    pre.add_argument("--meta", help="来源元数据 JSON（variant/revision/generatedAt/snapshotDigest）")
    pre.add_argument("--supply", help="可选：供应链结果 JSON（含 enabled/status/coverage/quotes）")
    pre.add_argument("--approved", help="可选：批准物料清单 JSON（企业批量生产模板用）")
    pre.add_argument("--change-record", help="可选：变更记录 JSON（修复记录/工程变更记录）")
    pre.add_argument("--waivers", help="可选：豁免记录 JSON（如无豁免传 {}；企业批量模板用）")
    pre.add_argument("--profile", default="personal", choices=list(PREFLIGHT_PROFILE_CHOICES),
                     help="交付场景模板：personal(个人打样)/smt(SMT 贴片)/strict(工程严格)/batch(企业批量)/offline(仅离线)")
    pre.add_argument("--variant", default="", help="覆盖/补充装配变体")
    pre.add_argument("--revision", default="", help="覆盖/补充生产修订号")
    pre.add_argument("--boards", type=int, default=1, help="估算用板数（默认 1）")
    pre.add_argument("-o", "--output", help="报告输出路径（.md / .html / .json），默认打印 Markdown")
    pre.add_argument("--json", action="store_true", help="以 JSON 输出完整打样前检查结果")
    pre.add_argument("--strict", action="store_true",
                     help="结论为 BLOCKED 或 INCOMPLETE 时返回退出码 1，便于 CI 门禁")

    # v0.6.5 生产交付中心：生成 / 校验生产交付 ZIP
    pkg = subparsers.add_parser(
        "package",
        help="生成生产交付 ZIP（00~06 分目录 + manifest.json + SHA256SUMS.txt；支持对外生产包/内部完整包）",
    )
    pkg.add_argument("bom", help="BOM CSV/XLSX 文件")
    pkg.add_argument("--snapshot", help="project-snapshot 导出的工程快照 JSON")
    pkg.add_argument("--pcb", help="PCB 元件导出清单 CSV/XLSX")
    pkg.add_argument("--cpl", help="贴片坐标文件 CSV/XLSX")
    pkg.add_argument("--catalog", help="采购参数目录 JSON/CSV/XLSX")
    pkg.add_argument("--meta", help="来源元数据 JSON")
    pkg.add_argument("--supply", help="可选：供应链结果 JSON（含 enabled/status/coverage/quotes）")
    pkg.add_argument("--approved", help="可选：批准物料清单 JSON（企业批量生产模板用）")
    pkg.add_argument("--change-record", help="可选：变更记录 JSON（同时写入 05_工程变更/修复记录.json）")
    pkg.add_argument("--waivers", help="可选：豁免记录 JSON（如无豁免传 {}；企业批量模板用）")
    pkg.add_argument("--previous-bom", help="可选：上一版本 BOM（用于生成 05_工程变更/版本对比报告.html）")
    pkg.add_argument("--profile", default="personal", choices=list(PREFLIGHT_PROFILE_CHOICES),
                     help="交付场景模板：personal/smt/strict/batch/offline")
    pkg.add_argument("--mode", default="production", choices=["production", "internal"],
                     help="交付包类型：production 对外生产交付包（默认，不含内部价格/记录）/ internal 内部工程完整包")
    pkg.add_argument("--variant", default="", help="覆盖/补充装配变体")
    pkg.add_argument("--revision", default="", help="覆盖/补充生产修订号")
    pkg.add_argument("--boards", type=int, default=1, help="估算用板数（默认 1）")
    pkg.add_argument("-o", "--output", required=True, help="输出 ZIP 路径")
    pkg.add_argument("--json", action="store_true", help="以 JSON 输出 manifest 摘要")
    pkg.add_argument("--strict", action="store_true",
                     help="打样前检查为 BLOCKED 或 INCOMPLETE 时仍生成交付包但返回退出码 1")

    pkg_chk = subparsers.add_parser(
        "package-check",
        help="校验交付 ZIP：目录结构、manifest、SHA256SUMS 与对外生产包脱敏约束",
    )
    pkg_chk.add_argument("archive", help="待校验的交付 ZIP 路径")
    pkg_chk.add_argument("--json", action="store_true", help="以 JSON 输出校验结果")

    # 采购料号参数交叉核对：用本地参数目录核对 BOM 中 R/C/L 的参数、封装、身份与多来源冲突
    verify = subparsers.add_parser(
        "verify",
        help="采购料号参数交叉核对（R/C/L 阻容感、精度/功率/耐压/电流/DCR、封装、身份与多来源冲突）",
    )
    verify.add_argument("bom", help="BOM CSV/XLSX 文件")
    verify.add_argument("--catalog", required=True, help="本地参数目录 JSON/CSV/XLSX（按采购料号/制造商料号索引）")
    verify.add_argument("--params", help="可选：BOM 要求补充参数 JSON（按位号或 supplier_pn:/mpn: 覆盖）")
    verify.add_argument("-o", "--output", help="报告输出路径（.md / .html / .json），默认打印 Markdown")
    verify.add_argument("--strict", action="store_true", help="存在 Error 时返回退出码 1，便于 CI 门禁")
    verify.add_argument("--json", action="store_true", help="以 JSON 输出完整核对结果")

    # 参数目录工具：模板、导入（CSV/XLSX -> 标准 JSON）、校验
    cat_p = subparsers.add_parser("catalog", help="参数目录工具：生成模板、导入 CSV/XLSX、校验目录")
    cat_sub = cat_p.add_subparsers(dest="catalog_command", required=True)
    c_tpl = cat_sub.add_parser("template", help="生成参数目录模板（.xlsx 或 .csv）")
    c_tpl.add_argument("-o", "--output", default="catalog_template.xlsx", help="模板输出路径（.xlsx / .csv）")
    c_imp = cat_sub.add_parser("import", help="把 CSV/XLSX 参数目录转换为标准 JSON")
    c_imp.add_argument("source", help="待导入的 CSV / XLSX / JSON 文件")
    c_imp.add_argument("-o", "--output", help="输出标准 JSON 路径；省略则打印到标准输出")
    c_imp.add_argument("--mapping", help="可选：手工列映射 JSON（{原表头: 标准字段}）")
    c_val = cat_sub.add_parser("validate", help="校验参数目录结构、字段与单位")
    c_val.add_argument("catalog", help="标准 JSON 目录路径")
    c_val.add_argument("--json", action="store_true", help="以 JSON 输出校验结果")

    # Benchmark：真实/注入案例统一评测，支持基线对比与 HTML/Markdown/JSON 报告
    bench = subparsers.add_parser("benchmark", help="工程质量评测：运行案例、校验数据集、对比基线、生成报告")
    bench_sub = bench.add_subparsers(dest="benchmark_command", required=True)
    b_run = bench_sub.add_parser("run", help="运行数据集并输出 JSON/Markdown/HTML 评测结果")
    b_run.add_argument("--dataset", required=True, help="数据集目录（可包含多个案例子目录）")
    b_run.add_argument("-o", "--output", help="输出报告路径（.json / .md / .html）；省略则打印 Markdown")
    b_run.add_argument("--type", action="append", default=[], choices=["real_annotated", "injected", "regression", "public", "holdout"],
                       help="只评指定类型，可重复传")
    b_run.add_argument("--json", action="store_true", help="标准输出打印 JSON 摘要（便于 CI 读取）")
    b_validate = bench_sub.add_parser("validate", help="校验数据集结构与路径，不执行审计")
    b_validate.add_argument("--dataset", required=True, help="数据集目录")
    b_validate.add_argument("--json", action="store_true", help="以 JSON 输出校验结果")
    b_compare = bench_sub.add_parser("compare", help="对比基线与当前结果，发现规则回退")
    b_compare.add_argument("--baseline", required=True, help="基线结果 JSON")
    b_compare.add_argument("--current", required=True, help="当前结果 JSON")
    b_compare.add_argument("-o", "--output", help="输出对比报告（.json/.md）；省略则打印 Markdown")
    b_compare.add_argument("--fail-on-regression", action="store_true", help="发现任何规则回退时返回退出码 1")
    b_report = bench_sub.add_parser("report", help="把结果 JSON 渲染为 HTML 或 Markdown 报告")
    b_report.add_argument("--input", required=True, help="benchmark run 生成的 JSON")
    b_report.add_argument("-o", "--output", required=True, help="报告输出路径（.html/.md/.json）")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "doctor":
        import json as _json
        from .doctor import doctor_markdown, run_doctor

        report = run_doctor(getattr(args, "service_url", "") or "")
        if getattr(args, "json", False):
            print(_json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(doctor_markdown(report))
        return 0 if report.get("ok") else 1

    if args.command == "project-snapshot":
        import json as _json
        from .bridge import load_project_snapshot

        project_path = Path(args.project)
        if not project_path.exists():
            print(f"[EasyBOM] 工程不存在：{project_path}")
            return 2
        try:
            snapshot, evidence = load_project_snapshot(
                project_path, headless=True,
                include_pcb=not args.no_pcb, variant=args.variant,
            )
        except Exception as exc:
            print(f"[EasyBOM] 工程快照导出失败：{exc}", file=sys.stderr)
            return 1
        out = Path(args.output)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.evidence:
            evidence_path = Path(args.evidence)
            evidence_path.parent.mkdir(parents=True, exist_ok=True)
            evidence_path.write_text(_json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            f"[EasyBOM] 工程快照：{snapshot.get('projectName') or project_path.stem}，"
            f"板 {evidence.get('boardCount', 0)}，原理图器件 {evidence.get('schematicComponents', 0)}，"
            f"PCB 器件 {evidence.get('pcbComponents', 0)} -> {out}"
        )
        return 0

    if args.command == "instances":
        import json as _json
        from .instances import build_instance_index, index_projection
        from .cpl import parse_cpl

        bom_path = Path(args.bom)
        if not bom_path.exists():
            print(f"[EasyBOM] BOM 不存在：{bom_path}")
            return 2
        items = load_bom(bom_path)
        snapshot = None
        if args.snapshot:
            snapshot = _json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
        cpl_rows = None
        if args.cpl:
            cpl_rows = list(parse_cpl(args.cpl).rows)
        index = build_instance_index(items, snapshot, cpl_rows=cpl_rows,
                                     project_id=args.project_id, variant=args.variant)
        if args.output:
            out = Path(args.output)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(_json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.json:
            print(_json.dumps(index_projection(index), ensure_ascii=False, indent=2))
        elif not args.output:
            s = index.get("summary") or {}
            print(
                f"[EasyBOM] 实例 {s.get('instanceCount', 0)} 个，BOM 行 {s.get('bomRowCount', 0)}，"
                f"已映射 {s.get('mappedBomRowCount', 0)}；歧义位号 "
                f"{', '.join(s.get('ambiguousDesignators') or []) or '无'}"
            )
        elif not args.json:
            s = index.get("summary") or {}
            print(f"[EasyBOM] 实例索引 {s.get('instanceCount', 0)} 个 -> {args.output}")
        return 0

    if args.command == "consistency":
        import json as _json
        from .consistency import (
            check_consistency_files,
            consistency_markdown,
            write_consistency_report,
        )

        bom_path = Path(args.bom)
        if not bom_path.exists():
            print(f"[EasyBOM] BOM 不存在：{bom_path}")
            return 2
        try:
            result = check_consistency_files(
                bom_path,
                snapshot_path=args.snapshot,
                pcb_path=args.pcb,
                cpl_path=args.cpl,
                catalog_path=args.catalog,
                meta_path=args.meta,
                profile=args.profile,
                variant=args.variant,
                revision=args.revision,
            )
        except (OSError, ValueError, _json.JSONDecodeError) as exc:
            print(f"[EasyBOM] 多源一致性检查失败：{exc}", file=sys.stderr)
            return 2
        if args.output:
            write_consistency_report(result, args.output)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        elif not args.output:
            print(consistency_markdown(result))
        else:
            conclusion = result.get("conclusion") or {}
            counts = result.get("counts") or {}
            print(
                f"[EasyBOM] 多源一致性：{conclusion.get('status', '')} — {conclusion.get('summary', '')}；"
                f"Error {counts.get('Error', 0)} / Warning {counts.get('Warning', 0)} / Info {counts.get('Info', 0)} "
                f"-> {args.output}"
            )
        conclusion = result.get("conclusion") or {}
        if args.strict and conclusion.get("status") in {"BLOCKED", "INCOMPLETE"}:
            return 1
        return 0

    if args.command == "preflight":
        import json as _json
        from .preflight import (
            preflight_files,
            preflight_markdown,
            write_preflight_report,
        )

        bom_path = Path(args.bom)
        if not bom_path.exists():
            print(f"[EasyBOM] BOM 不存在：{bom_path}")
            return 2
        try:
            result = preflight_files(
                bom_path,
                snapshot_path=args.snapshot,
                pcb_path=args.pcb,
                cpl_path=args.cpl,
                catalog_path=args.catalog,
                meta_path=args.meta,
                supply_path=args.supply,
                approved_path=args.approved,
                change_record_path=args.change_record,
                waivers_path=args.waivers,
                profile=args.profile,
                variant=args.variant,
                revision=args.revision,
                boards=args.boards,
            )
        except (OSError, ValueError, _json.JSONDecodeError) as exc:
            print(f"[EasyBOM] 打样前检查失败：{exc}", file=sys.stderr)
            return 2
        if args.output:
            write_preflight_report(result, args.output)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        elif not args.output:
            print(preflight_markdown(result))
        else:
            conclusion = result.get("conclusion") or {}
            counts = result.get("checklistCounts") or {}
            print(
                f"[EasyBOM] 打样前检查：{result.get('status', '')} — {result.get('summary', '')}；"
                f"必需检查 {conclusion.get('completedRequired', 0)}/{conclusion.get('totalRequired', 0)}，"
                f"阻塞 {conclusion.get('blockingCount', 0)} / 待确认 {conclusion.get('reviewCount', 0)} -> {args.output}"
            )
        if args.strict and result.get("status") in {"BLOCKED", "INCOMPLETE"}:
            return 1
        return 0

    if args.command == "package":
        import json as _json
        from .delivery import build_package_from_files, write_delivery_package

        bom_path = Path(args.bom)
        if not bom_path.exists():
            print(f"[EasyBOM] BOM 不存在：{bom_path}")
            return 2
        try:
            data, manifest = build_package_from_files(
                bom_path,
                snapshot_path=args.snapshot,
                pcb_path=args.pcb,
                cpl_path=args.cpl,
                catalog_path=args.catalog,
                meta_path=args.meta,
                supply_path=args.supply,
                approved_path=args.approved,
                change_record_path=args.change_record,
                waivers_path=args.waivers,
                previous_bom_path=args.previous_bom,
                profile=args.profile,
                variant=args.variant,
                revision=args.revision,
                boards=args.boards,
                mode=args.mode,
            )
            out = write_delivery_package(data, args.output)
        except (OSError, ValueError, _json.JSONDecodeError) as exc:
            print(f"[EasyBOM] 生成交付包失败：{exc}", file=sys.stderr)
            return 2
        if args.json:
            print(_json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            print(
                f"[EasyBOM] 已生成{'对外生产交付包' if args.mode == 'production' else '内部工程完整包'}：{out}"
                f"（{len(data)} 字节，{manifest.get('counts', {}).get('files', 0)} 个文件；"
                f"打样前检查状态 {manifest.get('status', '')}）"
            )
        if args.strict and manifest.get("status") in {"BLOCKED", "INCOMPLETE"}:
            return 1
        return 0

    if args.command == "package-check":
        import json as _json
        from .delivery import check_delivery_package

        check_result = check_delivery_package(args.archive)
        if args.json:
            print(_json.dumps(check_result, ensure_ascii=False, indent=2))
        else:
            if check_result.get("ok"):
                print(
                    f"[EasyBOM] 交付包校验通过：{args.archive}（{check_result.get('packageMode', '')}，"
                    f"{check_result.get('checkedFiles', 0)} 个文件已核对，状态 {check_result.get('status', '')}）"
                )
            else:
                print(f"[EasyBOM] 交付包校验失败：{args.archive}")
                for err in check_result.get("errors") or []:
                    print(f"  - {err}")
        return 0 if check_result.get("ok") else 1

    if args.command == "verify":
        import json as _json
        from .verify import (
            ParameterCatalog,
            verification_markdown,
            verify_bom_file,
            write_verification_report,
        )

        bom_path = Path(args.bom)
        try:
            catalog = ParameterCatalog.from_file(args.catalog)
            result = verify_bom_file(bom_path, catalog, args.params)
        except (OSError, ValueError, _json.JSONDecodeError) as exc:
            print(f"[EasyBOM] 参数核对失败：{exc}", file=sys.stderr)
            return 2
        if args.output:
            write_verification_report(result, args.output)
        if args.json:
            print(_json.dumps(result, ensure_ascii=False, indent=2))
        elif not args.output:
            print(verification_markdown(result))
        summary = result.get("summary") or {}
        cov = summary.get("coverage") or {}
        metrics = summary.get("metrics") or {}
        completion = (metrics.get("verification_completion_rate") or {})
        print(
            f"[EasyBOM] 采购参数核对：Error {summary.get('errorCount', 0)}，"
            f"Warning {summary.get('warningCount', 0)}，Info {summary.get('infoCount', 0)}；"
            f"核对完成率 {completion.get('percentage', 'N/A')}%"
            f"（{completion.get('numerator', 0)}/{completion.get('denominator', 0)}）；"
            f"旧口径覆盖率 {cov.get('percent', 'N/A')}%"
            + (f"，报告已写入 {args.output}" if args.output else ""),
            file=sys.stderr,
        )
        if args.strict and summary.get("errorCount", 0) > 0:
            return 1
        return 0

    if args.command == "catalog":
        import json as _json
        from .catalog import (
            catalog_payload_from_file,
            import_catalog,
            validate_catalog_payload,
            write_catalog_template,
        )

        try:
            if args.catalog_command == "template":
                out = write_catalog_template(args.output)
                print(f"[EasyBOM] 参数目录模板已生成：{out}", file=sys.stderr)
                return 0
            if args.catalog_command == "import":
                mapping = None
                if args.mapping:
                    mapping = _json.loads(Path(args.mapping).read_text(encoding="utf-8-sig"))
                payload = import_catalog(args.source, filename=Path(args.source).name, manual_mapping=mapping)
                text = _json.dumps(payload, ensure_ascii=False, indent=2)
                if args.output:
                    out = Path(args.output)
                    out.parent.mkdir(parents=True, exist_ok=True)
                    out.write_text(text, encoding="utf-8")
                    report = payload.get("importReport") or {}
                    print(
                        f"[EasyBOM] 已导入参数目录：{len(payload.get('entries') or [])} 条，"
                        f"映射 {len(report.get('mappedFields') or {})} 列，"
                        f"未识别 {len(report.get('unknownHeaders') or [])} 列，"
                        f"警告 {len(report.get('warnings') or [])} 条，问题 {len(report.get('issues') or [])} 条"
                        + (f"；输出 {out}" if args.output else ""),
                        file=sys.stderr,
                    )
                else:
                    print(text)
                return 0
            if args.catalog_command == "validate":
                payload = catalog_payload_from_file(args.catalog)
                report = validate_catalog_payload(payload)
                if args.json:
                    print(_json.dumps(report, ensure_ascii=False, indent=2))
                else:
                    status = "通过" if report["ok"] else "未通过"
                    print(f"[EasyBOM] 目录校验{status}：{report['entryCount']} 条；"
                          f"错误 {len(report['errors'])}，警告/提示 {len(report['warnings'])}")
                    for err in report["errors"]:
                        print(f"  [错误] {err}")
                    for warn in report["warnings"]:
                        print(f"  [提示] {warn}")
                return 0 if report["ok"] else 1
        except (OSError, ValueError, _json.JSONDecodeError) as exc:
            print(f"[EasyBOM] 参数目录操作失败：{exc}", file=sys.stderr)
            return 2

    if args.command in {"cpl-check", "cpl"}:
        import json as _json
        from .cpl import (
            COORDINATE_MISMATCH_SUGGESTION,
            check_bom_cpl,
            classify_bom_item,
            compare_cpl_to_pcb,
            cpl_markdown,
            cpl_result_to_dict,
            parse_cpl,
            snapshot_validation_brief,
            snapshot_validation_summary,
        )
        from .instances import normalize_snapshot
        from .rules import AuditIssue, summarize_issues

        bom_path = Path(args.bom)
        cpl_path = Path(args.cpl)
        items = load_bom(bom_path)
        parsed_cpl = parse_cpl(cpl_path)
        raw_result = check_bom_cpl(items, parsed_cpl)
        cpl_snapshot_validation: Dict[str, Any] = {}
        if getattr(args, "snapshot", None):
            try:
                raw_snapshot = _json.loads(Path(args.snapshot).read_text(encoding="utf-8-sig"))
            except (OSError, _json.JSONDecodeError) as exc:
                print(f"[EasyBOM] 工程快照读取失败：{exc}", file=sys.stderr)
                return 2
            boards = normalize_snapshot(raw_snapshot).get("boards") or []
            non_smt_refs = {
                str(ref).upper()
                for it in items if classify_bom_item(it) != "smt"
                for ref in (it.designators or [])
            }
            cpl_snapshot_validation = compare_cpl_to_pcb(
                boards, parsed_cpl, excluded_designators=non_smt_refs
            )
            if cpl_snapshot_validation.get("status") == "FAILED":
                for it in cpl_snapshot_validation.get("issues") or []:
                    if it.get("severity") != "error":
                        continue
                    code = it.get("code") or ""
                    if code in {"invalid_cpl_coordinate", "duplicate_cpl_designator", "cpl_only_designators"}:
                        continue
                    ev = it.get("evidence") or {}
                    row_no = int((ev.get("cpl") or {}).get("row") or ev.get("cplRow") or 0)
                    raw_result["issues"].append(AuditIssue(
                        level="Error",
                        rule="pcb_cpl_side_mismatch" if code == "layer_mismatch" else "pcb_cpl_coordinate_mismatch",
                        designators=[it.get("designator")] if it.get("designator") else [],
                        message=it.get("message") or "",
                        suggestion=COORDINATE_MISMATCH_SUGGESTION,
                        row_number=row_no,
                    ))
                raw_result["counts"] = summarize_issues(raw_result["issues"])
                raw_result["ok"] = int(raw_result["counts"].get("Error") or 0) == 0
        else:
            cpl_snapshot_validation = compare_cpl_to_pcb([], parsed_cpl)
        if args.output and Path(args.output).suffix.lower() == ".json":
            result = cpl_result_to_dict(raw_result, bom_path.name, cpl_path.name)
            result["cplSnapshotValidation"] = snapshot_validation_summary(cpl_snapshot_validation)
            _write_output(_json.dumps(result, ensure_ascii=False, indent=2), args.output)
        else:
            md = cpl_markdown(raw_result, bom_path.name, cpl_path.name)
            snap_status = str(cpl_snapshot_validation.get("status") or "")
            if snap_status:
                block = ["", "## 快照 ↔ CPL 坐标校验", "",
                         f"- 状态：{snap_status}",
                         f"- 一致位号：{cpl_snapshot_validation.get('matched', 0)}，"
                         f"不一致位号：{cpl_snapshot_validation.get('mismatched', 0)}，"
                         f"比对位号：{cpl_snapshot_validation.get('compared', 0)}"]
                unit_info = cpl_snapshot_validation.get("unit") or {}
                block.append(f"- 单位：快照 {unit_info.get('snapshot') or '未声明'}，"
                             f"CPL {unit_info.get('cpl') or {}}")
                if snap_status in {"FAILED", "UNVERIFIED"}:
                    block.append(f"- 说明：{snapshot_validation_brief(cpl_snapshot_validation) or cpl_snapshot_validation.get('reason', '')}")
                md = md.rstrip() + "\n" + "\n".join(block) + "\n"
            _write_output(md, args.output)
        counts = raw_result.get("counts") or {}
        print(
            f"[EasyBOM] BOM↔CPL 检查：Error {counts.get('Error', 0)}，"
            f"Warning {counts.get('Warning', 0)}，Info {counts.get('Info', 0)}"
            + (f"；快照↔CPL：{cpl_snapshot_validation.get('status', '')}"
               if getattr(args, "snapshot", None) else ""),
            file=sys.stderr,
        )
        if args.strict and counts.get("Error", 0) > 0:
            return 1
        return 0

    if args.command == "benchmark":
        import json as _json
        from .benchmark import (
            compare_markdown,
            compare_reports,
            report_markdown,
            run_benchmark,
            validate_dataset,
            write_report,
        )

        sub = args.benchmark_command
        if sub == "validate":
            result = validate_dataset(args.dataset)
            if args.json:
                print(_json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"[EasyBOM] Benchmark 数据集校验：{args.dataset}")
                for item in result.get("results") or []:
                    mark = "OK" if item["ok"] else "FAIL"
                    print(f"  [{mark}] {item['case']}")
                    for e in item.get("errors") or []:
                        print(f"    错误：{e}")
                    for w in item.get("warnings") or []:
                        print(f"    提示：{w}")
                for e in result.get("errors") or []:
                    print(f"  错误：{e}")
            return 0 if result.get("ok") else 1

        if sub == "run":
            report = run_benchmark(args.dataset, output=None, dataset_types=args.type or None)
            if args.output:
                write_report(report, args.output)
            elif not args.json:
                print(report_markdown(report))
            if args.json:
                summary = {k: v for k, v in report.items() if k not in ("cases",)}
                summary["caseCount"] = len(report.get("cases") or [])
                print(_json.dumps(summary, ensure_ascii=False, indent=2))
            s = report["summary"]
            m = s["metrics"]
            print(
                f"[EasyBOM] Benchmark：{s['scoredCases']}/{s['cases']} 案例完成，"
                f"TP {m['tp']} / FP {m['fp']} / FN {m['fn']}"
                + (f"，报告已写入 {args.output}" if args.output else ""),
                file=sys.stderr,
            )
            return 0 if s["errorCases"] == 0 else 2

        if sub == "report":
            input_path = Path(args.input)
            if not input_path.exists():
                print(f"[EasyBOM] 找不到结果文件：{input_path}", file=sys.stderr)
                return 1
            data = _json.loads(input_path.read_text(encoding="utf-8"))
            out = write_report(data, args.output)
            print(f"[EasyBOM] Benchmark 报告已生成：{out}")
            return 0

        if sub == "compare":
            b_path, c_path = Path(args.baseline), Path(args.current)
            for p in (b_path, c_path):
                if not p.exists():
                    print(f"[EasyBOM] 找不到结果文件：{p}", file=sys.stderr)
                    return 1
            baseline = _json.loads(b_path.read_text(encoding="utf-8"))
            current = _json.loads(c_path.read_text(encoding="utf-8"))
            diff = compare_reports(baseline, current)
            if args.output:
                out = Path(args.output)
                out.parent.mkdir(parents=True, exist_ok=True)
                if out.suffix.lower() == ".json":
                    out.write_text(_json.dumps(diff, ensure_ascii=False, indent=2), encoding="utf-8")
                else:
                    out.write_text(compare_markdown(diff), encoding="utf-8")
                print(f"[EasyBOM] 对比报告已生成：{out}")
            else:
                print(compare_markdown(diff))
            if args.fail_on_regression and diff.get("hasRegression"):
                return 1
            return 0

    if args.command == "fix":
        import hashlib
        import json as _json
        from .fixplan import build_fix_plan, fix_change_record, fixed_bom_csv

        source_path = Path(args.bom)
        items = load_bom(source_path)
        source_bytes = source_path.read_bytes() if source_path.exists() else b""
        source_hash = hashlib.sha256(source_bytes).hexdigest() if source_bytes else ""
        selected = [x.strip() for x in str(getattr(args, "select", "") or "").split(",") if x.strip()] or None

        if getattr(args, "apply_plan", None):
            plan_path = Path(args.apply_plan)
            if not plan_path.exists():
                print(f"[EasyBOM] 找不到修复计划：{plan_path}", file=sys.stderr)
                return 1
            plan = _json.loads(plan_path.read_text(encoding="utf-8"))
            planned_hash = str(plan.get("sourceHash") or "")
            if planned_hash and source_hash and planned_hash != source_hash and not getattr(args, "force", False):
                print("[EasyBOM] 源 BOM 与修复计划生成时不一致；请重新用 fix --preview --plan 生成计划，"
                      "或确认后加 --force 强制应用。", file=sys.stderr)
                return 2
        else:
            issues = audit_items(items, rule_pack=getattr(args, "rule_pack", "") or "")
            plan = build_fix_plan(items, issues)

        if selected is not None:
            for action in plan.get("actions") or []:
                if action.get("kind") == "auto":
                    action["selected"] = action.get("changeId") in selected

        if getattr(args, "plan", None):
            plan_path = Path(args.plan)
            plan_path.parent.mkdir(parents=True, exist_ok=True)
            plan_to_write = {
                **plan,
                "source": str(source_path),
                "sourceHash": source_hash,
                "generatedAt": __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            plan_path.write_text(_json.dumps(plan_to_write, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[EasyBOM] 修复计划已导出：{plan_path}")

        if getattr(args, "preview", False) or (getattr(args, "plan", None) and not getattr(args, "apply_plan", None) and not args.output):
            print(f"[EasyBOM] 修复预览：{plan.get('summary')}")
            for action in plan.get("actions") or []:
                if action.get("kind") == "auto":
                    mark = "☑" if action.get("selected", True) else "☐"
                    print(f"  {mark} {action.get('changeId')} · {action.get('designator')} · {action.get('field')}: "
                          f"{action.get('from')} → {action.get('to')}（{action.get('ruleTitle') or action.get('rule')}，低风险）")
            return 0

        out = Path(args.output) if args.output else source_path.with_suffix(".fixed.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        csv_text = fixed_bom_csv(items, plan, selected_ids=selected)
        out.write_text(csv_text, encoding="utf-8")
        if getattr(args, "record", None):
            record = fix_change_record(items, plan, source=str(args.bom), selected_ids=selected, result_csv=csv_text)
            record_path = Path(args.record)
            record_path.parent.mkdir(parents=True, exist_ok=True)
            record_path.write_text(_json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[EasyBOM] 修改记录已导出：{record_path}")
        applied = 0
        print(f"[EasyBOM] 修复计划：{plan.get('summary')}")
        for action in plan.get("actions") or []:
            if action.get("kind") == "auto":
                if selected is not None and action.get("changeId") not in selected:
                    continue
                applied += 1
                print(f"  自动 · {action.get('changeId')} · {action.get('designator')} · {action.get('field')}: "
                      f"{action.get('from')} → {action.get('to')}")
        print(f"[EasyBOM] 修订 BOM 已导出：{out}（应用自动修复 {applied} 项）")
        return 0

    if args.command == "undo":
        import json as _json
        from .fixplan import undo_fix_items

        record_path = Path(args.record)
        input_path = Path(args.input)
        if not record_path.exists():
            print(f"[EasyBOM] 找不到修改记录：{record_path}", file=sys.stderr)
            return 1
        if not input_path.exists():
            print(f"[EasyBOM] 找不到修订 BOM：{input_path}", file=sys.stderr)
            return 1
        record = _json.loads(record_path.read_text(encoding="utf-8"))
        items = load_bom(input_path)
        result = undo_fix_items(items, record)
        out = Path(args.output) if args.output else input_path.with_suffix(".restored.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        from .fixplan import _items_to_csv

        out.write_text(_items_to_csv(result["items"]), encoding="utf-8")
        if args.json:
            summary = {k: v for k, v in result.items() if k != "items"}
            print(_json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(f"[EasyBOM] {result['summary']}")
            for c in result["conflicts"]:
                print(f"  冲突 · {c['designator']} · {c['field']}：当前 {c.get('current')!r}，"
                      f"修订前 {c['before']!r}，修订后 {c['after']!r}（{c['reason']}）")
            print(f"[EasyBOM] 恢复 BOM 已导出：{out}")
        return 0

    if args.command == "product":
        from .product import build_product_bom, load_manifest, product_csv, product_markdown

        manifest = load_manifest(args.manifest)
        result = build_product_bom(manifest, variant=args.variant or "")
        if args.output and Path(args.output).suffix.lower() == ".csv":
            _write_output(product_csv(result), args.output)
        else:
            _write_output(product_markdown(result), args.output)
        print(f"[EasyBOM] 整机「{result['name']}」：归并 {len(result['rows'])} 种物料，"
              f"跳过 DNP {result['skippedDnp']} 行", file=sys.stderr)
        return 0

    if args.command == "gate":
        import json as _json
        from .gate import evaluate_gate, gate_markdown
        from .notify import post_webhook
        from .rules import summarize_issues

        provider = _open_provider(args)
        file_reports = []
        all_md = []
        total_counts = {"Error": 0, "Warning": 0, "Info": 0, "items": 0}
        try:
            for bom in args.boms:
                p = Path(bom)
                if not p.exists():
                    file_reports.append({"file": str(bom), "error": "文件不存在", "passed": False,
                                         "counts": {"Error": 0, "Warning": 0, "Info": 0}, "blocking": 0})
                    continue
                try:
                    items = load_bom(p)
                    issues = audit_items(items, provider=provider, rule_pack=getattr(args, "rule_pack", "") or "")
                    result = evaluate_gate(issues, args.fail_level, args.ignore_rule)
                    counts = summarize_issues(issues)
                    for k in ("Error", "Warning", "Info"):
                        total_counts[k] += counts.get(k, 0)
                    total_counts["items"] += len(items)
                    md = gate_markdown(p.name, issues, result)
                    all_md.append(md)
                    file_reports.append({
                        "file": str(bom), "passed": result["passed"], "counts": counts,
                        "blocking": result["blocking"], "waived": result["waived"],
                        "blockingRules": result["blockingRules"],
                    })
                except Exception as exc:
                    file_reports.append({"file": str(bom), "error": f"审计失败：{exc}", "passed": False,
                                         "counts": {"Error": 0, "Warning": 0, "Info": 0}, "blocking": 0})
        finally:
            _close_provider(provider)

        passed = bool(file_reports) and all(r.get("passed") for r in file_reports)
        report = {"passed": passed, "failLevel": args.fail_level, "total": total_counts, "files": file_reports}
        if args.webhook:
            title = args.title
            status = "✅ 通过" if passed else "❌ 未通过"
            text = f"**{title}：{status}**\n" + "\n\n".join(all_md)
            try:
                sent = post_webhook(args.webhook, title, text, meta=report)
                print(f"[EasyBOM] 已推送 webhook（{sent.get('channel')}）", file=sys.stderr)
            except Exception as exc:
                print(f"[EasyBOM] webhook 推送失败：{exc}", file=sys.stderr)
        if args.json:
            _write_output(_json.dumps(report, ensure_ascii=False, indent=2), args.output)
        else:
            _write_output("\n\n".join(all_md), args.output)
        return 0 if passed else 1

    if args.command == "serve":
        # 延迟导入：只有跑 serve 时才需要 HTTP 服务与页面模块
        from .server import serve as run_server

        run_server(host=args.host, port=args.port, open_browser=not args.no_open)
        return 0

    if args.command == "render":
        from .server import audit_bytes, render_page_with_data

        bom_path = Path(args.bom)
        payload = audit_bytes(bom_path.read_bytes(), bom_path.name, bool(args.ai))
        out = Path(args.output) if args.output else bom_path.with_suffix(".audit.html")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_page_with_data(payload), encoding="utf-8")
        counts = payload["counts"]
        print(f"已生成 {out}")
        print(f"物料 {counts['items']} 行 · Error {counts['Error']} / Warning {counts['Warning']} / Info {counts['Info']}")
        return 0

    if args.command == "audit":
        items = load_bom(args.bom)
        # 供应链数据源默认关闭（NullProvider）；传 --catalog 或 --lcsc 才做核对。
        provider = _open_provider(args)
        try:
            issues = audit_items(items, provider=provider, rule_pack=getattr(args, "rule_pack", "") or "")
            source_name = Path(args.bom).name
            supply_status = provider.status_line(len(collect_part_numbers(items)))
        finally:
            _close_provider(provider)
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
        # 传 --catalog / --lcsc 时把供应链命中项一并写进“待确认项”，让核对表覆盖到库存/停产类问题。
        provider = _open_provider(args)
        try:
            issues = audit_items(items, provider=provider)
        finally:
            _close_provider(provider)
        _write_output(build_checklist_csv(items, issues), args.output)
        return 0

    if args.command == "audit-dir":
        # 批量审计：目录里每个 CSV/XLSX 各跑一遍离线规则，汇总成一张表。
        from .batch import audit_directory, batch_report, single_file_report

        root = Path(args.directory)
        if not root.is_dir():
            print(f"[EasyBOM] 目录不存在：{root}")
            return 2
        provider = _open_provider(args)
        try:
            results = audit_directory(root, provider=provider)
        finally:
            _close_provider(provider)
        if not results:
            print(f"[EasyBOM] 目录下没有找到 BOM 文件（.csv / .xlsx）：{root}")
            return 2

        _write_output(batch_report(results, root), args.output)

        if args.details:
            # 单文件报告按相对路径镜像存放（board.csv → board.csv.md），避免不同子目录同名互相覆盖。
            details_dir = Path(args.details)
            for result in results:
                if not result.ok:
                    continue
                target = details_dir / (result.rel_path + ".md")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(single_file_report(result), encoding="utf-8")

        failed = [r for r in results if not r.ok]
        print(
            f"[EasyBOM] 批量审计 {len(results)} 个 BOM：成功 {len(results) - len(failed)}，"
            f"读取失败 {len(failed)}"
        )
        if args.output:
            print(f"[EasyBOM] 汇总报告：{args.output}")
        if args.details:
            print(f"[EasyBOM] 单文件报告目录：{args.details}")
        return 1 if failed else 0

    if args.command == "audit-project":
        # 延迟导入：桥接层依赖本机 lceda-pro 安装，仅在该子命令下才需要。
        from .bridge import load_project_bom, load_projects_bom

        project_paths = [Path(p) for p in args.projects]
        missing = [p for p in project_paths if not p.exists()]
        if missing:
            # 路径写错是最常见的使用错误，先拦下而不是让 EDA 抛出难懂的异常。
            for p in missing:
                print(f"[EasyBOM] 工程不存在：{p}")
            return 2

        # --headless 需要透传到单工程加载器，其余参数走默认实现。
        loader = None
        if args.headless:
            loader = lambda p, out_csv: load_project_bom(p, out_csv, headless=True)  # noqa: E731

        results, evidences = load_projects_bom(
            project_paths,
            output_dir=args.bom_dir or None,
            loader=loader,
        )

        out = Path(args.output) if args.output else None
        multi = len(project_paths) > 1
        written: List[tuple[str, str]] = []
        provider = _open_provider(args)
        try:
            for project_path, items in results.items():
                stem = Path(project_path).stem
                if out is None:
                    target = None
                elif multi:
                    # 多工程时 -o 是目录，报告按工程名分别落盘，避免互相覆盖。
                    out.mkdir(parents=True, exist_ok=True)
                    target = str(out / f"{stem}_audit.{args.format}")
                else:
                    target = str(out)

                issues = audit_items(items, provider=provider)
                source_name = f"{stem}（工程桥接）"
                supply_status = provider.status_line(len(collect_part_numbers(items)))
                _write_report(
                    audit_report(items, issues, source_name, supply_status),
                    lambda i=items, s=issues, n=source_name, st=supply_status: report_docx.build_audit_docx(
                        i, s, n, st
                    ),
                    target,
                    html_builder=lambda i=items, s=issues, n=source_name, st=supply_status: report_html.build_audit_html(
                        i, s, n, st
                    ),
                )
                written.append((project_path, target or "终端"))
        finally:
            _close_provider(provider)

        print(_bridge_summary_lines(evidences, written))
        success = sum(1 for e in evidences if e.get("ok"))
        if success == 0:
            # 全部工程失败时返回非零，便于脚本或 CI 判定，而不是静默成功。
            print("\n[EasyBOM] 所有工程均未能读取，请检查 EDA 安装与工程路径。")
            return 1
        return 0

    parser.error("未知命令")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

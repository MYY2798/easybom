"""批量审计样例库里的每一块板，输出一份可对比的基线/复盘数据。

为什么单独写这个脚本而不是塞进 CLI：这是「评估规则本身」用的工具，输入是
``output/.bridge`` 下按板导出的 BOM，输出是按规则聚合的命中统计。它不改产品
行为，但每次改规则都要靠它回答两个问题——误报降了没有、真问题有没有被顺手放过。

用法::

    python tools/audit_samples.py                # 打印汇总 + 写 output/audit20/
    python tools/audit_samples.py --tag after    # 打标签，便于改规则前后对比
"""

from __future__ import annotations

import argparse
import re
import json
from collections import Counter, defaultdict
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easybom.io import load_bom                     # noqa: E402
from easybom.rules import audit_items, rule_title   # noqa: E402

BRIDGE = ROOT / "output" / ".bridge"
OUT_DIR = ROOT / "output" / "audit20"


def boards() -> list[dict]:
    """列出全部待审板子。

    目录命名有两套历史写法（``S01_boards`` 与 ``S01_550W_MOSS_boards``），所以按
    工程号把同号目录合起来找：先收全部 ``*_boards`` 下的板级 CSV，同一块板只留一份；
    一个都找不到时才退回工程级 ``*_bom.csv``，避免整包 BOM 冒充单板。
    """
    projects: dict[str, list[Path]] = {}
    board_dirs: dict[str, list[Path]] = {}
    for p in BRIDGE.iterdir():
        if not p.is_dir() or not p.name.startswith("S"):
            continue
        sid = p.name.split("_")[0]
        if re.fullmatch(r"S\d{2}", sid) is None:
            continue
        if p.name.endswith("_boards"):
            board_dirs.setdefault(sid, []).append(p)
        else:
            projects.setdefault(sid, []).append(p)

    found: list[dict] = []
    for sid in sorted(set(projects) | set(board_dirs)):
        seen_stem: set[str] = set()
        for d in sorted(board_dirs.get(sid, [])):
            for csv in sorted(d.glob("*.csv")):
                # 同一块板在 S10_boards 与 S10_XMPowerKit_boards 下各有一份，
                # 去掉工程号前缀后同名即视为同一块板，避免重复计数。
                key = re.sub(r"^S\d{2}_", "", csv.stem)
                if key in seen_stem:
                    continue
                seen_stem.add(key)
                found.append({"id": sid, "project": projects.get(sid, [d])[0].name,
                              "board": csv.stem, "path": csv})
        if seen_stem:
            continue
        for project_dir in sorted(projects.get(sid, [])):
            whole = project_dir / f"{project_dir.name}_bom.csv"
            if whole.exists():
                found.append({"id": sid, "project": project_dir.name,
                              "board": project_dir.name, "path": whole})
    return found


def audit_one(path: Path) -> dict:
    try:
        items = load_bom(path)
    except Exception as exc:  # 单个文件读不了不应该打断整批
        return {"error": f"{type(exc).__name__}: {exc}", "items": 0, "issues": []}
    issues = audit_items(items)
    rows = [{"rule": it.rule, "level": it.level, "title": rule_title(it.rule),
             "designators": list(it.designators), "message": it.message,
             "suggestion": it.suggestion or it.action or ""} for it in issues]
    return {"error": "", "items": len(items), "issues": rows}


def main() -> int:
    global BRIDGE
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="baseline", help="输出文件名后缀，如 baseline / after")
    ap.add_argument("--bridge", default=str(BRIDGE), help="板级 BOM 根目录（默认 output/.bridge）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    BRIDGE = Path(args.bridge)

    targets = boards()
    if not targets:
        print("没找到样例 BOM：先确认 output/.bridge 下有按板导出的 CSV")
        return 2

    per_board: list[dict] = []
    rule_boards: Counter = Counter()       # 命中该规则的板子数
    rule_rows: Counter = Counter()         # 该规则累计条数
    rule_level: dict[str, str] = {}
    samples: dict[str, list[str]] = defaultdict(list)

    for t in targets:
        result = audit_one(t["path"])
        counts = Counter(row["level"] for row in result["issues"])
        per_board.append({
            "id": t["id"], "project": t["project"], "board": t["board"],
            "file": str(t["path"]),
            "items": result["items"],
            "error": counts.get("Error", 0),
            "warning": counts.get("Warning", 0),
            "info": counts.get("Info", 0),
            "read_error": result["error"],
        })
        seen_in_board = set()
        for row in result["issues"]:
            rule_rows[row["rule"]] += 1
            rule_level[row["rule"]] = row["level"]
            if row["rule"] not in seen_in_board:
                seen_in_board.add(row["rule"])
                rule_boards[row["rule"]] += 1
            if len(samples[row["rule"]]) < 3:
                who = ", ".join(row["designators"][:4]) or "-"
                samples[row["rule"]].append(f"{t['id']}/{t['board']} [{who}] {row['message'][:90]}")

    rule_table = [{
        "rule": rule,
        "title": rule_title(rule),
        "level": rule_level[rule],
        "rows": rule_rows[rule],
        "boards": rule_boards[rule],
        "samples": samples[rule],
    } for rule in rule_rows]
    rule_table.sort(key=lambda r: (-r["rows"], r["rule"]))

    totals = {
        "boards": len(per_board),
        "items": sum(b["items"] for b in per_board),
        "error": sum(b["error"] for b in per_board),
        "warning": sum(b["warning"] for b in per_board),
        "info": sum(b["info"] for b in per_board),
        "read_failed": [b["board"] for b in per_board if b["read_error"]],
    }

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"tag": args.tag, "totals": totals, "boards": per_board, "rules": rule_table}
    (OUT_DIR / f"{args.tag}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [
        f"# 样例库审计（{args.tag}）",
        "",
        f"- 板子：{totals['boards']} 块，物料 {totals['items']} 行",
        f"- Error {totals['error']} / Warning {totals['warning']} / Info {totals['info']}",
        "",
        "| 工程 | 板 | 物料 | E | W | I |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for b in per_board:
        lines.append(f"| {b['id']} | {b['board']} | {b['items']} | {b['error']} | {b['warning']} | {b['info']} |")
    lines += ["", "## 规则命中分布", "", "| 规则 | 名称 | 级别 | 条数 | 命中板数 |", "| --- | --- | --- | ---: | ---: |"]
    for r in rule_table:
        lines.append(f"| `{r['rule']}` | {r['title']} | {r['level']} | {r['rows']} | {r['boards']} |")
    lines += ["", "## 每条规则的样例", ""]
    for r in rule_table:
        lines.append(f"### {r['rule']}（{r['rows']} 条 / {r['boards']} 板）")
        lines += [f"- {s}" for s in r["samples"]] or ["- （无）"]
        lines.append("")
    (OUT_DIR / f"{args.tag}.md").write_text("\n".join(lines), encoding="utf-8")

    if not args.quiet:
        print(f"板子 {totals['boards']} 块，物料 {totals['items']} 行，"
              f"E{totals['error']} / W{totals['warning']} / I{totals['info']}")
        print(f"输出：output/audit20/{args.tag}.json / .md")
        for r in rule_table[:12]:
            print(f"  {r['rule']:<32} {r['level']:<8} {r['rows']:>5} 条 / {r['boards']:>3} 板")
        if totals["read_failed"]:
            print("读取失败：", ", ".join(totals["read_failed"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""从单一权威 JSON 同步 EDA CLI 导出脚本里的坐标基准常量（P0-01）。

用法：
    python tools/sync_snapshot_basis.py --check   # CI/测试：只检查是否同步
    python tools/sync_snapshot_basis.py --write   # 修改权威 JSON 后重新生成 JS 常量块

GUI 页面由 easybom/server.py render_page() 运行时注入同一份 JSON，无需生成。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASIS_JSON = ROOT / "easybom" / "eda_snapshot_basis.json"
CLI_JS = ROOT / "tools" / "export_project_snapshot.js"
START = "// <easybom:basis:start>"
END = "// </easybom:basis:end>"


def render_block() -> str:
    data = json.loads(BASIS_JSON.read_text(encoding="utf-8"))
    body = json.dumps(data, ensure_ascii=False, indent=2)
    lines = [
        START,
        "// 本块由 tools/sync_snapshot_basis.py 从 easybom/eda_snapshot_basis.json 自动生成，请勿手工修改。",
        "const EDA_SNAPSHOT_BASIS = " + body + ";",
        "const PCB_COORD_UNIT = EDA_SNAPSHOT_BASIS.unit;",
        "const PCB_COORDINATE_BASIS = Object.assign({}, EDA_SNAPSHOT_BASIS.pcbCoordinateBasis);",
        "const EDA_SNAPSHOT_SCHEMA_VERSION = EDA_SNAPSHOT_BASIS.snapshotSchemaVersion;",
        END,
    ]
    return "\n".join(lines)


def current_block(text: str) -> str:
    i = text.find(START)
    j = text.find(END)
    if i < 0 or j < 0 or j < i:
        raise SystemExit("export_project_snapshot.js 缺少 easybom:basis 标记块")
    return text[i:j + len(END)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    text = CLI_JS.read_text(encoding="utf-8")
    expected = render_block()
    actual = current_block(text)
    if args.check:
        if actual.strip() != expected.strip():
            print("FAIL: tools/export_project_snapshot.js 的坐标基准块与 easybom/eda_snapshot_basis.json 不一致")
            return 1
        print("OK: EDA 快照坐标基准定义与权威 JSON 一致")
        return 0
    updated = text.replace(actual, expected)
    CLI_JS.write_text(updated, encoding="utf-8", newline="\n")
    print("已写入 " + str(CLI_JS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
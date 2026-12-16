#!/usr/bin/env python3
"""把 Benchmark JSON 渲染为 HTML/Markdown 报告（等价于 `easybom benchmark report`）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easybom.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["benchmark", "report", *sys.argv[1:]]))
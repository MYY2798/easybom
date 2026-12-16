#!/usr/bin/env python3
"""对比 Benchmark 基线与当前结果（等价于 `easybom benchmark compare`）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easybom.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["benchmark", "compare", *sys.argv[1:]]))
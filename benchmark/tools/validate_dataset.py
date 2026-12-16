#!/usr/bin/env python3
"""校验 Benchmark 数据集（等价于 `easybom benchmark validate`）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from easybom.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["benchmark", "validate", *sys.argv[1:]]))
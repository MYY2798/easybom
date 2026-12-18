"""EDA 工程快照坐标基准的唯一权威定义（P0-01）。

GUI 页面（easybom/server_page.py）在 render_page 时注入本 JSON；EDA CLI 导出脚本
（tools/export_project_snapshot.js）中的同名块由 tools/sync_snapshot_basis.py 从本文件
生成。两侧不再各自手工维护常量，测试会校验生成结果与权威定义完全一致。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

_BASIS_PATH = Path(__file__).with_name("eda_snapshot_basis.json")
EDA_SNAPSHOT_BASIS: Dict[str, Any] = json.loads(_BASIS_PATH.read_text(encoding="utf-8"))
EDA_SNAPSHOT_SCHEMA_VERSION: str = str(EDA_SNAPSHOT_BASIS.get("snapshotSchemaVersion") or "2.0")
EDA_PCB_COORD_UNIT: str = str(EDA_SNAPSHOT_BASIS.get("unit") or "mil")
EDA_PCB_COORDINATE_BASIS: Dict[str, Any] = dict(EDA_SNAPSHOT_BASIS.get("pcbCoordinateBasis") or {})


def basis_json() -> str:
    """返回可安全嵌入 <script> 的 JSON 文本。"""
    return json.dumps(EDA_SNAPSHOT_BASIS, ensure_ascii=False).replace("</", "<\\/")
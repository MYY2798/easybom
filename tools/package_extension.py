"""把 extension/ 打包成 .eext（嘉立创 EDA 扩展包）。

.eext 就是一个 zip：根目录放 extension.json，entry 指向包内相对路径（这里是 dist/index），
iframe 页面按 openIFrame 的路径规则一起打进去。官方 SDK 的 npm run build 做的也是这件事，
这里用标准库实现，好处是别人 clone 仓库后不必装 Node 就能打出同样的包：

    python tools/package_extension.py

产物：build/easybom_v<version>.eext
"""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT_DIR = ROOT / "extension"
OUT_DIR = ROOT / "build"

# 打包时要跳过的开发期文件（对应官方 SDK 的 .edaignore 语义，这里只列必需的几个）
# 注意：README.md / CHANGELOG.md / LICENSE 必须随扩展包携带，供扩展广场详情页和审核使用。
SKIP_NAMES = {".edaignore", "package.json", "package-lock.json", "tsconfig.json",
              "eslint.config.mjs"}
SKIP_DIRS = {"node_modules", "src", "build", "config", "__pycache__"}


def _version() -> str:
    data = json.loads((EXT_DIR / "extension.json").read_text(encoding="utf-8"))
    return str(data.get("version") or "0.0.0")


def _files() -> list[Path]:
    picked: list[Path] = []
    for path in sorted(EXT_DIR.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(EXT_DIR)
        if any(part in SKIP_DIRS for part in rel.parts[:-1]):
            continue
        if rel.name in SKIP_NAMES or rel.suffix == ".pyc":
            continue
        picked.append(path)
    return picked


def main() -> int:
    if not (EXT_DIR / "extension.json").is_file():
        print("找不到 extension/extension.json，无法打包", file=sys.stderr)
        return 1
    if not (EXT_DIR / "dist" / "index.js").is_file():
        print("找不到 extension/dist/index.js：入口缺失，装进 EDA 会无法加载", file=sys.stderr)
        return 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    target = OUT_DIR / f"easybom_v{_version()}.eext"
    files = _files()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in files:
            zf.write(path, path.relative_to(EXT_DIR).as_posix())

    size = target.stat().st_size / 1024
    print(f"已打包 {len(files)} 个文件 → {target}（{size:.1f} KB）")
    for path in files:
        print("  " + path.relative_to(EXT_DIR).as_posix())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
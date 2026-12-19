"""扩展广场上架前检查：清单、随包文档与隐私约束。"""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def test_extension_manifest_required_marketplace_fields():
    data = json.loads((EXT / "extension.json").read_text(encoding="utf-8"))
    for key in ("name", "uuid", "displayName", "description", "version", "license", "categories"):
        assert data.get(key), f"extension.json 缺少 {key}"
    assert re.fullmatch(r"[0-9a-f]{32}", data["uuid"])
    assert data["version"] == "0.6.7"
    # 许可证必须与仓库根 LICENSE（MIT）一致，避免广场审核信息冲突
    assert data["license"] == "MIT"
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")
    assert data["homepage"].startswith("https://github.com/")
    assert data["bugs"].startswith("https://github.com/")


def test_extension_package_ships_readme_changelog_and_license():
    for name in ("README.md", "CHANGELOG.md", "LICENSE"):
        assert (EXT / name).is_file(), f"扩展目录缺少 {name}"
    script = (ROOT / "tools" / "package_extension.py").read_text(encoding="utf-8")
    skip_line = next(line for line in script.splitlines() if line.startswith("SKIP_NAMES"))
    assert "README.md" not in skip_line
    assert "CHANGELOG.md" not in skip_line


def test_extension_package_has_no_personal_email():
    """扩展广场禁止个人隐私信息：扩展目录内不得出现个人邮箱。"""
    for path in EXT.rglob("*"):
        if not path.is_file() or path.suffix.lower() in {".png", ".jpg", ".jpeg", ".ico", ".zip"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not EMAIL_RE.search(text), f"扩展文件 {path.relative_to(EXT)} 出现了邮箱地址"


def test_extension_icon_meets_marketplace_size_requirement():
    """扩展广场要求自定义图标 1:1、PNG/JPEG、至少 200×200、不超过 5MB。"""
    data = json.loads((EXT / "extension.json").read_text(encoding="utf-8"))
    logo_rel = data["images"]["logo"]
    assert logo_rel == "./images/logo.png"
    raw = (EXT / "images" / "logo.png").read_bytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    width, height = struct.unpack(">II", raw[16:24])
    assert width == height and width >= 200, f"图标尺寸 {width}x{height} 不满足至少 200×200"
    assert len(raw) <= 5 * 1024 * 1024


def test_extension_failure_guide_uses_windows_installer_not_python():
    html = (EXT / "iframe" / "index.html").read_text(encoding="utf-8")
    assert "EasyBOM-Setup-v0.6.7-x64.exe" in html
    assert "pip install -e ." not in html
    assert "python -m venv" not in html
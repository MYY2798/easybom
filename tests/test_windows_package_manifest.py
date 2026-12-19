"""Windows 冻结包清单回归：内置包数据 JSON 不能漏打。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_windows_spec_bundles_easybom_json_data():
    spec = (ROOT / "tools" / "easybom.spec").read_text(encoding="utf-8")
    assert 'glob("*.json")' in spec
    assert 'DATAS.append((str(_json_file), "easybom"))' in spec
    assert (ROOT / "easybom" / "eda_snapshot_basis.json").is_file()
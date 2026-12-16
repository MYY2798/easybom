"""v0.5.4 Windows 启动器 / 环境诊断 / 健康检查能力测试。"""
from __future__ import annotations

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

from easybom import __version__
from easybom import gui
from easybom.doctor import doctor_markdown, run_doctor
from easybom.server import serve_in_thread


def test_doctor_report_and_markdown(tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))
    report = run_doctor("http://127.0.0.1:9")  # 不可用端口：应给出 INFO 而不是 FAIL
    assert report["ok"] is True
    assert report["version"] == __version__
    names = {c["name"]: c for c in report["checks"]}
    assert names["BOM 文件解析"]["status"] == "PASS"
    assert names["CPL 文件解析"]["status"] == "PASS"
    assert names["本地服务"]["status"] == "INFO"
    text = doctor_markdown(report)
    assert "EasyBOM 环境诊断" in text and "[PASS] BOM 文件解析" in text


def test_doctor_detects_running_service(tmp_path, monkeypatch):
    monkeypatch.setenv("EASYBOM_CONFIG_DIR", str(tmp_path / "cfg"))
    httpd, base_url = serve_in_thread()
    try:
        report = run_doctor(base_url)
        svc = next(c for c in report["checks"] if c["name"] == "本地服务")
        assert svc["status"] == "PASS" and __version__ in svc["message"]
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_health_has_application_and_capabilities():
    httpd, base_url = serve_in_thread()
    try:
        with urllib.request.urlopen(base_url + "/api/health", timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["application"] == "EasyBOM"
        assert data["status"] == "ok"
        assert data["api_version"] == 1
        assert data["port"] == httpd.server_address[1]
        assert data["capabilities"]["audit"] is True
        assert data["capabilities"]["verify"] is True
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_gui_probe_and_existing_server_detection():
    httpd, base_url = serve_in_thread()
    try:
        port = httpd.server_address[1]
        assert gui.probe_health(base_url)["application"] == "EasyBOM"
        assert gui.find_existing_server(start=port, tries=1) == base_url
        assert gui.find_existing_server(start=port + 1, tries=1) is None
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_gui_pick_free_port_and_command(monkeypatch):
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    busy = sock.getsockname()[1]
    try:
        picked = gui.pick_free_port(start=busy, tries=5)
        assert picked != busy and busy <= picked < busy + 5
    finally:
        sock.close()
    cmd = gui.server_command(8799)
    assert "serve" in cmd and "--no-open" in cmd and "8799" in cmd


def test_cli_doctor_json(tmp_path, monkeypatch):
    env = dict(**__import__("os").environ)
    env["EASYBOM_CONFIG_DIR"] = str(tmp_path / "cfg")
    proc = subprocess.run(
        [sys.executable, "-m", "easybom", "doctor", "--json", "--service-url", "http://127.0.0.1:9"],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["ok"] is True and data["version"] == __version__


def test_gui_module_imports_without_tkinter():
    # 无图形环境 CI 也能 import；tkinter 只在真正打开启动器时才加载
    assert callable(gui.main)
    assert callable(gui.start_server_process)


def test_extension_candidates_finds_release_or_build(monkeypatch):
    # 开发环境至少能找到 release/ 或 build/ 下的 eext
    items = gui.extension_candidates()
    if items:
        assert items[0].suffix == ".eext"
    else:
        assert gui.extension_path() is None
"""本机用户配置：模型 Key 与规则开关。

为什么单独放一个模块：配置要在「服务端」和「AI 适配层」两边都能读，而且必须落在
用户目录（Windows 是 ``%APPDATA%\\easybom\\config.json``，其他系统是 ``~/easybom``），
不能进仓库、不能被打进 .eext、也不出现在日志里。

优先级：环境变量 > 配置文件。这样老用户原来的 ``.env`` 仍然生效，新用户可以在页面里
填 Key，不用去改文件。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List

AI_FIELDS = ("provider", "base_url", "api_key", "model")


def config_dir() -> Path:
    """配置目录；``EASYBOM_CONFIG_DIR`` 只给测试用。"""
    override = os.getenv("EASYBOM_CONFIG_DIR", "").strip()
    if override:
        return Path(override)
    appdata = os.getenv("APPDATA") or ""
    base = Path(appdata) if appdata else Path.home()
    return base / "easybom"


def config_path() -> Path:
    return config_dir() / "config.json"


def load() -> Dict[str, Any]:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(data: Dict[str, Any]) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def ai_settings() -> Dict[str, str]:
    """配置文件里的模型设置（不含环境变量合并）。"""
    ai = load().get("ai") or {}
    if not isinstance(ai, dict):
        return {}
    return {key: str(ai.get(key) or "").strip() for key in AI_FIELDS}


def update_ai(values: Dict[str, Any]) -> Dict[str, Any]:
    """写入模型设置：只覆盖显式给出的字段，空字符串表示「清空这一项」。"""
    data = load()
    ai = data.get("ai")
    if not isinstance(ai, dict):
        ai = {}
    for key in AI_FIELDS:
        if key in values:
            ai[key] = str(values.get(key) or "").strip()
    data["ai"] = ai
    save(data)
    return ai


def disabled_rules() -> List[str]:
    rules = load().get("rules") or {}
    if not isinstance(rules, dict):
        return []
    raw = rules.get("disabled") or []
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if str(item).strip()]


def update_rules(disabled: Any) -> List[str]:
    data = load()
    rules = data.get("rules")
    if not isinstance(rules, dict):
        rules = {}
    if isinstance(disabled, (list, tuple, set)):
        rules["disabled"] = [str(item) for item in disabled if str(item).strip()]
    data["rules"] = rules
    save(data)
    return disabled_rules()
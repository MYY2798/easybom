"""可选大模型解读适配器。

设计原则：
- 规则审计始终离线运行；模型只负责把规则结果整理成中文解读；
- 未配置环境变量时自动回退，不阻塞 CLI；
- 密钥只从环境变量读取，不写入仓库、日记或报告。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from .rules import AuditIssue, summarize_issues as count_issues


def _load_dotenv() -> None:
    """启动时从项目根 `.env` 补入未设置的环境变量（不覆盖已有值）。

    `.env` 仅存在于本地并被 .gitignore 忽略；解析只在模块导入时执行一次，
    离线测试通过删除环境变量即可回到回退路径，不会被本地 `.env` 重新注入。
    """
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.is_file():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


@dataclass
class AIResult:
    available: bool
    summary: str
    provider: str
    error: str = ""


def _config() -> Dict[str, str]:
    return {
        "base_url": os.getenv("EASYBOM_AI_BASE_URL", "").rstrip("/"),
        "api_key": os.getenv("EASYBOM_AI_API_KEY", ""),
        "model": os.getenv("EASYBOM_AI_MODEL", ""),
    }


def fallback_summary(issues: List[AuditIssue]) -> str:
    counts = count_issues(issues)
    return (
        f"本地规则统计：Error {counts['Error']} 项，Warning {counts['Warning']} 项，"
        f"Info {counts['Info']} 项。请优先处理 Error，再复核 Warning；Info 为补充提示。"
    )


def _build_prompt(issues: List[AuditIssue], context: str = "") -> str:
    lines = [
        "你是硬件 BOM 审计助手。只根据下面的规则审计结果做中文归纳，不要推荐替代料，不要修改电路或 PCB。",
    ]
    if context:
        lines.append(f"工程背景：{context}")
    lines.append("审计结果：")
    for issue in issues:
        refs = ", ".join(issue.designators) or "—"
        lines.append(f"- [{issue.level}] {issue.rule} | 位号：{refs} | {issue.message} | 规则兜底建议：{issue.suggestion}")
    lines.append(
        "请输出：1) 风险优先级（按 Error → Warning → Info 排序，说明先处理哪些）；"
        "2) 需要人工确认的器件及原因；"
        "3) 整改建议：Error 与 Warning 按位号逐条给出可执行动作（如补料号、核对数量、合并相同料号行、更正位号前缀或格式等）；"
        "Info 类为规范提示，合并成一段归纳即可，不必逐条展开，控制整体篇幅。"
        "不要推荐替代料，不要修改电路或 PCB。"
    )
    return "\n".join(lines)


def summarize_issues(issues: List[AuditIssue], context: str = "") -> AIResult:
    """调用兼容 OpenAI Chat Completions 接口的模型；失败或未配置时回退本地摘要。"""
    config = _config()
    if not (config["api_key"] and config["base_url"] and config["model"]):
        return AIResult(available=False, summary=fallback_summary(issues), provider="offline-rules")

    payload: Dict[str, Any] = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": "你是严谨的硬件工程物料审计助手，表达简洁、保守。"},
            {"role": "user", "content": _build_prompt(issues, context)},
        ],
        "temperature": 0.2,
        # 本任务只对既有规则结果做归纳，关闭深度思考，避免推理令牌挤占正文额度。
        "thinking": {"type": "disabled"},
        # 大板问题较多时逐条建议需要更大额度，避免正文在中途被截断。
        "max_tokens": 1600,
    }
    request = Request(
        url=f"{config['base_url']}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['api_key']}",
        },
        method="POST",
    )

    try:
        with urlopen(request, timeout=20) as response:
            body = json.loads(response.read().decode("utf-8"))
        summary = body["choices"][0]["message"]["content"].strip()
        return AIResult(available=True, summary=summary, provider=config["model"])
    except (URLError, TimeoutError, KeyError, ValueError, json.JSONDecodeError) as exc:
        return AIResult(
            available=False,
            summary=fallback_summary(issues),
            provider=config["model"],
            error=f"模型调用失败，已回退本地规则摘要：{type(exc).__name__}",
        )

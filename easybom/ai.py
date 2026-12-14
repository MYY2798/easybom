"""可选大模型解读适配器。

设计原则：
- 规则审计始终离线运行；模型只负责把规则结果整理成中文解读；
- 未配置环境变量时自动回退，不阻塞 CLI；
- 支持主用 + 备选两家候选，按顺序尝试：主用失败自动切备选，都失败再回退本地规则摘要；
- 两家都走 OpenAI 兼容的 `/chat/completions`，因此换厂商只需改环境变量，不改代码；
- 密钥只从环境变量读取，不写入仓库、日记或报告。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List
from urllib.error import HTTPError, URLError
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
    """一次解读的结果；note 用于说明主备切换，error 只表示硬失败。"""

    available: bool
    summary: str
    provider: str
    error: str = ""
    note: str = ""
    attempts: List[str] = field(default_factory=list)


@dataclass
class _Provider:
    """一个 OpenAI 兼容的模型候选（主用或备选）。"""

    label: str
    base_url: str
    api_key: str
    model: str
    thinking: str = "auto"

    @property
    def display(self) -> str:
        # 报告里显示“厂商/模型”，便于一眼看出这段建议是哪家模型写的。
        return f"{self.label}/{self.model}" if self.label else self.model

    @property
    def ready(self) -> bool:
        """三项配置齐全才算可用，缺一项直接跳过该候选。"""
        return bool(self.base_url and self.api_key and self.model)


def _timeout() -> int:
    """单次请求超时秒数，允许用环境变量覆盖。

    默认 45 秒：实测国产模型在 1200 字级审计提示词下约需 20 秒，
    20 秒会被卡在边界上导致误判为失败；而主用端口不可达时是秒级失败，不会白等。
    """
    try:
        return max(5, int(os.getenv("EASYBOM_AI_TIMEOUT", "45")))
    except ValueError:
        return 45


def _providers() -> List[_Provider]:
    """按 主用 → 备选 的顺序返回可用候选；同族重复配置只保留一次，避免重复计费。"""
    candidates = [
        _Provider(
            label=os.getenv("EASYBOM_AI_PROVIDER", "deepseek").strip() or "deepseek",
            base_url=os.getenv("EASYBOM_AI_BASE_URL", "").rstrip("/"),
            api_key=os.getenv("EASYBOM_AI_API_KEY", ""),
            model=os.getenv("EASYBOM_AI_MODEL", ""),
            thinking=os.getenv("EASYBOM_AI_THINKING", "auto").strip().lower() or "auto",
        ),
        _Provider(
            label=os.getenv("EASYBOM_AI_BACKUP_PROVIDER", "backup").strip() or "backup",
            base_url=os.getenv("EASYBOM_AI_BACKUP_BASE_URL", "").rstrip("/"),
            api_key=os.getenv("EASYBOM_AI_BACKUP_API_KEY", ""),
            model=os.getenv("EASYBOM_AI_BACKUP_MODEL", ""),
            thinking=os.getenv("EASYBOM_AI_BACKUP_THINKING", "auto").strip().lower() or "auto",
        ),
    ]
    providers: List[_Provider] = []
    seen = set()
    for provider in candidates:
        if not provider.ready:
            continue
        key = (provider.base_url, provider.model, provider.api_key)
        if key in seen:
            continue
        seen.add(key)
        providers.append(provider)
    return providers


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


def _payload(provider: _Provider, issues: List[AuditIssue], context: str) -> Dict[str, Any]:
    """构造 Chat Completions 请求体；厂商专有参数只在对应端点上加。"""
    payload: Dict[str, Any] = {
        "model": provider.model,
        "messages": [
            {"role": "system", "content": "你是严谨的硬件工程物料审计助手，表达简洁、保守。"},
            {"role": "user", "content": _build_prompt(issues, context)},
        ],
        "temperature": 0.2,
        # 大板问题较多时逐条建议需要更大额度，避免正文在中途被截断。
        "max_tokens": 1600,
    }
    # 思考开关按厂商显式控制，避免“一律关闭”把不支持关闭的模型打回 400：
    # - off：强制关思考（适合默认开思考、正文会被推理挤掉的模型，如 GLM-4.5/4.7）；
    # - auto：仅 DeepSeek 端点默认关（其 thinking 为专有字段，别家不认识会报 400）；
    # - 其他值（如 on）：完全不下发，交给厂商默认行为（适合 glm-5.4 这类始终思考的模型）。
    mode = (provider.thinking or "auto").strip().lower()
    if mode == "off" or (mode == "auto" and "deepseek" in provider.base_url):
        payload["thinking"] = {"type": "disabled"}
    return payload


def _request_chat(provider: _Provider, payload: Dict[str, Any]) -> Dict[str, Any]:
    """向单个候选发一次请求，返回解析后的响应体；失败时抛异常由上层捕获。"""
    request = Request(
        url=f"{provider.base_url}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {provider.api_key}",
        },
        method="POST",
    )
    with urlopen(request, timeout=_timeout()) as response:
        return json.loads(response.read().decode("utf-8"))


def _exc_text(exc: BaseException) -> str:
    """把异常压成一句可读原因，用于报告里的切换说明。"""
    # HTTPError 是 URLError 的子类，必须先判，才能拿到状态码。
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, TimeoutError):
        return "请求超时"
    if isinstance(exc, URLError):
        reason = str(exc.reason)
        # 系统级报错可能很长（含 WinError 全句），截断避免报告里挤成一整行。
        if len(reason) > 60:
            reason = reason[:60] + "…"
        return f"网络不可达（{reason}）"
    if isinstance(exc, (KeyError, IndexError, ValueError)):
        return "响应格式异常"
    return type(exc).__name__


def summarize_issues(issues: List[AuditIssue], context: str = "") -> AIResult:
    """依次尝试主用与备选候选，首个成功即返回；全部失败回退本地摘要。"""
    providers = _providers()
    if not providers:
        return AIResult(available=False, summary=fallback_summary(issues), provider="offline-rules")

    attempts: List[str] = []
    for index, provider in enumerate(providers):
        try:
            body = _request_chat(provider, _payload(provider, issues, context))
            summary = body["choices"][0]["message"]["content"].strip()
        except (URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
            # json.JSONDecodeError 是 ValueError 子类，已被一并覆盖。
            attempts.append(f"{provider.display}：{_exc_text(exc)}")
            continue

        note = ""
        if index > 0:
            note = f"主用候选不可用（{'；'.join(attempts)}），已自动切换到备选 {provider.display}。"
        return AIResult(
            available=True,
            summary=summary,
            provider=provider.display,
            note=note,
            attempts=attempts,
        )

    return AIResult(
        available=False,
        summary=fallback_summary(issues),
        provider=providers[0].display,
        error="模型调用失败，已回退本地规则摘要。" + "；".join(attempts),
        attempts=attempts,
    )
"""可选大模型解读适配器。

设计原则：
- 规则审计始终离线运行、定级权在规则引擎；模型只复核规则结果，并在问题相关的
  物料行上补充值得人工核对的线索，不新增 Error/Warning/Info 定级，也不绕过规则下结论；
- 未配置环境变量时自动回退，不阻塞 CLI；
- 支持主用 + 备选两家候选，按顺序尝试：主用失败自动切备选，都失败再回退本地规则摘要；
- 两家都走 OpenAI 兼容的 `/chat/completions`，因此换厂商只需改环境变量，不改代码；
- 密钥只从环境变量读取，不写入仓库、日记或报告。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from . import userconfig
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
    """按 主用 → 备选 的顺序返回可用候选；同族重复配置只保留一次，避免重复计费。

    取值顺序：环境变量（含 .env）优先，缺项再看用户配置文件（页面里填的 Key）。
    这样老用户原来的配置照常生效，新用户不必去改文件。
    """
    saved = userconfig.ai_settings()

    def pick(env_key: str, cfg_key: str, default: str = "") -> str:
        return (os.getenv(env_key, "") or saved.get(cfg_key, "") or default).strip()

    candidates = [
        _Provider(
            label=pick("EASYBOM_AI_PROVIDER", "provider", "deepseek"),
            base_url=pick("EASYBOM_AI_BASE_URL", "base_url").rstrip("/"),
            api_key=pick("EASYBOM_AI_API_KEY", "api_key"),
            model=pick("EASYBOM_AI_MODEL", "model"),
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


def _related_items(issues: List[AuditIssue], items: Optional[List[Any]]) -> List[Any]:
    """挑出规则命中位号涉及的物料行，作为模型复核的原始上下文。

    大板行数多，不把全部物料塞进提示词；只附问题定位到位号的行，模型补充观察
    也只在这些行内提出，避免对没看过的物料下判断。规则没定位到位号时，回退取
    前若干行，保证上下文不是空表。
    """
    if not items:
        return []
    refs: set = set()
    for issue in issues:
        refs.update(issue.designators)
    related = [item for item in items if refs & set(item.designators)]
    if not related:
        related = items[:50]
    return related


def _build_prompt(issues: List[AuditIssue], context: str = "", items: Optional[List[Any]] = None) -> str:
    lines = [
        "你是硬件 BOM 审计助手。规则引擎已完成定级，你只复核规则结果并在问题相关物料行上补充待核对线索；"
        "不要新增问题级别，不要推荐替代料，不要修改电路或 PCB。",
    ]
    if context:
        lines.append(f"工程背景：{context}")
    lines.append("规则审计结果（定级以规则引擎为准）：")
    for issue in issues:
        refs = ", ".join(issue.designators) or "—"
        lines.append(f"- [{issue.level}] {issue.rule} | 位号：{refs} | {issue.message} | 规则兜底建议：{issue.suggestion}")

    related = _related_items(issues, items)
    if related:
        lines.append("")
        lines.append("问题相关物料行字段（仅供核对，空值记 —；不得据此编造料号、库存、价格或规格书结论）：")
        for item in related:
            qty = item.quantity if item.quantity is not None else "—"
            lines.append(
                f"- 位号：{item.designator_text or '—'} | 分类：{item.category or '—'} | "
                f"备注：{item.comment or '—'} | 值：{item.value or '—'} | 封装：{item.footprint or '—'} | "
                f"制造商料号：{item.mpn or '—'} | 供应商料号：{item.supplier_pn or '—'} | 数量：{qty}"
            )

    lines.append("")
    lines.append("请严格按下面固定格式输出，不要输出格式之外的内容：")
    lines.append("第一行固定为结论概览：「结论概览：明确错误 X 条，风险疑点 Y 条，信息不足 Z 条」。")
    lines.append("第二行起输出一张 Markdown 表格，表头固定为这八列：")
    lines.append("| 位号 | 类别 | 检查项 | 发现 | 证据 | 风险 | 建议动作 | 人工确认 |")
    lines.append("表格填写要求：")
    lines.append(
        "1) 每条发现占一行，按 Error → Warning → Info 顺序排列；规则命中的项逐条列出，"
        "此外可以补充你基于上面物料行字段发现的疑点。"
    )
    lines.append(
        "2) 「类别」只能填「明确错误」「风险疑点」「信息不足」之一，表示你对这条发现的把握程度，"
        "不是问题严重级别（级别以规则引擎为准）。"
    )
    lines.append(
        "3) 「检查项」填本次核对的规则键或字段名（如 missing_mpn、封装、数量、备注一致性）。"
    )
    lines.append(
        "4) 「证据」只写上面输入里实际出现的内容（字段值或规则命中项），不要编造；"
        "「风险」写可能造成的采购或装配影响，不写无依据的电气推断。"
    )
    lines.append(
        "5) 无法判断的内容，「发现」栏写「无法判断」，「人工确认」栏写「需工程师核对」，不要猜测。"
    )
    lines.append(
        "约束：不要推荐替代料，不要判断替代料是否电气等效，不要编造库存/价格/规格书结论，"
        "不要修改电路或 PCB。"
    )
    return "\n".join(lines)


def _payload_from_prompt(provider: _Provider, prompt: str,
                         max_tokens: int = 1600) -> Dict[str, Any]:
    """用一段现成的提示词构造请求体。

    单独抽出来是为了让「分批发给模型」复用同一套厂商参数逻辑：分批只是换提示词，
    端点、思考开关、温度都不应该跟着变，否则分批与整批的结论风格会不一致。
    """
    payload: Dict[str, Any] = {
        "model": provider.model,
        "messages": [
            {"role": "system", "content": "你是严谨的硬件工程物料审计助手，表达简洁、保守。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        # 大板问题较多时逐条建议需要更大额度，避免正文在中途被截断。
        "max_tokens": max_tokens,
    }
    # 思考开关按厂商显式控制，避免“一律关闭”把不支持关闭的模型打回 400：
    # - off：强制关思考（适合默认开思考、正文会被推理挤掉的模型，如 GLM-4.5/4.7）；
    # - auto：仅 DeepSeek 端点默认关（其 thinking 为专有字段，别家不认识会报 400）；
    # - 其他值（如 on）：完全不下发，交给厂商默认行为（适合 glm-5.4 这类始终思考的模型）。
    mode = (provider.thinking or "auto").strip().lower()
    if mode == "off" or (mode == "auto" and "deepseek" in provider.base_url):
        payload["thinking"] = {"type": "disabled"}
    return payload


def _payload(provider: _Provider, issues: List[AuditIssue], context: str,
             items: Optional[List[Any]] = None) -> Dict[str, Any]:
    """构造 Chat Completions 请求体；厂商专有参数只在对应端点上加。"""
    return _payload_from_prompt(provider, _build_prompt(issues, context, items))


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


def summarize_issues(issues: List[AuditIssue], context: str = "",
                     items: Optional[List[Any]] = None) -> AIResult:
    """依次尝试主用与备选候选，首个成功即返回；全部失败回退本地摘要。

    ``items`` 为原始物料行列表，可选传入：模型只在规则命中位号相关的行上复核与
    补充线索；不传时行为与旧版一致，只基于规则结果归纳。
    """
    providers = _providers()
    if not providers:
        return AIResult(available=False, summary=fallback_summary(issues), provider="offline-rules")

    attempts: List[str] = []
    for index, provider in enumerate(providers):
        try:
            body = _request_chat(provider, _payload(provider, issues, context, items))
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


# ---------------------------------------------------------------------------
# 三档审计模式：离线规则 / 网页版一键 AI 分析 / 自带 Key 联网（支持超大工程分批）
# ---------------------------------------------------------------------------

# 页面和 CLI 共用这三个名字，避免两边各写一套字符串。
MODE_OFFLINE = "offline"
MODE_PASTE = "paste"
MODE_API = "api"
MODES = (MODE_OFFLINE, MODE_PASTE, MODE_API)

MODE_LABEL = {
    MODE_OFFLINE: "离线规则",
    MODE_PASTE: "网页版一键分析",
    MODE_API: "自带 Key 联网",
}


def build_prompt_pack(issues: List[AuditIssue], context: str = "",
                      items: Optional[List[Any]] = None) -> str:
    """生成网页版 AI 分析用的完整提示词。

    与联网模式的提示词完全相同，只是不经过 API：服务端会通过本机浏览器自动送进
    DeepSeek 网页版并抓回回复解析，零 API 费用，结论格式仍然一致。
    """
    return _build_prompt(issues, context, items)


_TABLE_KEYS = ("designator", "category", "check", "finding", "evidence", "risk", "action", "confirm")
_TABLE_HEAD = ("位号", "类别", "检查项", "发现", "证据", "风险", "建议动作", "人工确认")


def parse_audit_table(text: str) -> List[Dict[str, str]]:
    """把模型回复里的八列 Markdown 表解析成结构化行。

    页面回填与联网模式共用：只要用户贴回来的是那张表（多张表也支持），就能解析。
    解析失败返回空列表，由调用方提示「没找到八列表格」，不要假装成功。
    """
    rows: List[Dict[str, str]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < len(_TABLE_HEAD):
            continue
        # 分隔行 |---|---| 与表头行都跳过
        if all(set(c) <= set("-: ") for c in cells):
            continue
        if tuple(c.replace(" ", "") for c in cells[:len(_TABLE_HEAD)]) == _TABLE_HEAD:
            continue
        rows.append(dict(zip(_TABLE_KEYS, cells[:len(_TABLE_KEYS)])))
    return rows


def estimate_cost(prompt_chars: int, reply_chars: int = 0) -> Dict[str, Any]:
    """粗略估算一次联网复核的 token 与费用。

    只用于页面上给用户一个量级（DeepSeek 官方价：输入约 ¥1/百万 token、
    输出约 ¥2/百万 token）。宁可估高一点，也不要让用户以为完全免费。
    """
    tokens_in = int(prompt_chars / 1.5) + 1
    tokens_out = int(reply_chars / 1.5) + 1
    yuan = tokens_in / 1_000_000 * 1.0 + tokens_out / 1_000_000 * 2.0
    return {
        "tokensIn": tokens_in,
        "tokensOut": tokens_out,
        "yuan": round(yuan, 4),
        "baseline": "DeepSeek 官方价（输入¥1/M、输出¥2/M），估算值，以账单为准",
    }


def summarize_batched(issues: List[AuditIssue], context: str = "",
                      items: Optional[List[Any]] = None,
                      batch_size: int = 40, max_batches: int = 12,
                      progress: Optional[Any] = None) -> AIResult:
    """把问题切成若干批依次送模型，最后拼成一份 Markdown。

    为什么需要：S11 泰山派这类工程有上百条问题，整批送会让回复被 max_tokens
    截断，模型只写完前 20 条就断在半句上。分批后每批回复都完整，页面再按批展示。

    ``progress(done, total)`` 可选，服务端用它把进度写进日志；失败时保留已完成批次，
    并在结果里说明哪一批没跑完，不静默丢弃。
    """
    providers = _providers()
    if not providers:
        return AIResult(available=False, summary=fallback_summary(issues), provider="offline-rules")
    if not issues:
        return AIResult(available=False, summary=fallback_summary(issues),
                        provider=providers[0].display,
                        error="没有可复核的问题条目。")

    total_issues = min(len(issues), batch_size * max_batches)
    batches = [issues[i:i + batch_size] for i in range(0, total_issues, batch_size)]
    chunks: List[str] = []
    attempts: List[str] = []
    used_provider = providers[0].display
    failed = 0

    for index, batch in enumerate(batches, start=1):
        prompt = _build_prompt(batch, context, items)
        body_text = ""
        for provider in providers:
            try:
                body = _request_chat(provider, _payload_from_prompt(provider, prompt))
                body_text = body["choices"][0]["message"]["content"].strip()
                used_provider = provider.display
                break
            except (URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
                attempts.append(f"{provider.display}：{_exc_text(exc)}")
                continue
        if not body_text:
            failed += 1
            continue
        if len(batches) > 1:
            chunks.append(f"### 第 {index}/{len(batches)} 批（本批 {len(batch)} 条规则命中）")
        chunks.append(body_text)
        if progress:
            try:
                progress(index, len(batches))
            except Exception:  # 进度回调失败不能影响审计结果
                pass

    if not chunks:
        return AIResult(
            available=False,
            summary=fallback_summary(issues),
            provider=providers[0].display,
            error="模型调用失败，已回退本地规则摘要。" + "；".join(attempts),
            attempts=attempts,
        )

    note = ""
    if len(batches) > 1:
        note = f"共 {len(batches)} 批，按批合并输出。"
    if failed:
        note += f"其中 {failed} 批调用失败，未包含在结果里。"
    if len(issues) > total_issues:
        note += f"另有 {len(issues) - total_issues} 条超出单次批数上限（max_batches={max_batches}），未送入模型。"

    return AIResult(
        available=True,
        summary="\n\n".join(chunks),
        provider=used_provider,
        note=note,
        attempts=attempts,
    )
"""Webhook 通知：把门禁/审计摘要发到飞书、钉钉、企业微信或自建 HTTP 服务。

只发文本摘要（问题条数、阻塞规则、前几条问题），不上传 BOM 原文或料号明细；
发送失败不阻断本地审计结果，调用方决定是否提示。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Dict, Any


def detect_channel(url: str) -> str:
    low = (url or "").lower()
    if "feishu" in low or "larksuite" in low or "open.feishu" in low:
        return "feishu"
    if "dingtalk" in low or "dingtalk.com" in low:
        return "dingtalk"
    if "weixin" in low or "qyapi.weixin" in low:
        return "wecom"
    return "generic"


def build_payload(url: str, title: str, markdown: str, meta: Dict[str, Any] | None = None) -> Dict[str, Any]:
    channel = detect_channel(url)
    if channel == "feishu":
        return {"msg_type": "text", "content": {"text": f"{title}\n{markdown}"}}
    if channel == "dingtalk":
        return {"msgtype": "markdown", "markdown": {"title": title, "text": markdown}}
    if channel == "wecom":
        return {"msgtype": "markdown", "markdown": {"content": markdown}}
    return {"title": title, "text": markdown, "meta": meta or {}}


def post_webhook(url: str, title: str, markdown: str, meta: Dict[str, Any] | None = None,
                 timeout: float = 10.0) -> Dict[str, Any]:
    """POST 摘要到 webhook；HTTP 非 2xx 时抛 RuntimeError，由调用方决定是否继续。"""
    if not (url or "").strip():
        raise ValueError("webhook 地址为空")
    payload = build_payload(url, title, markdown, meta)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "EasyBOM-notify"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")[:300]
            if resp.status < 200 or resp.status >= 300:
                raise RuntimeError(f"webhook 返回 HTTP {resp.status}：{body}")
            return {"ok": True, "status": resp.status, "channel": detect_channel(url), "body": body}
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"webhook 返回 HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"webhook 发送失败：{exc.reason}") from exc
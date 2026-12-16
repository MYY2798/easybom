"""mode-2 网页版 AI 审计：自动驱动本机浏览器里的 DeepSeek 网页版。

为什么需要这一层：
- 旧版 mode-2 让用户自己复制提示词、再复制回复贴回页面，两步断开，体验像半成品；
- 普通用户手里往往只有 DeepSeek 网页版账号、没有 API Key，又希望点一下就能出审计表；
- 这里用 Playwright 驱动本机已安装的 Edge/Chrome（不额外下载浏览器内核），
  自动打开 DeepSeek 网页版、发送规则审计提示词、等待回复、抓回 Markdown 表格并解析。

登录态保存在本机 ``%APPDATA%/easybom/web_profile``，首次使用需要用户在弹出的浏览器窗口
里登录一次（扫码或手机号），之后点一次「AI 分析」即可全自动完成，不消耗 API token。
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import userconfig
from .ai import parse_audit_table

DEEPSEEK_URL = "https://chat.deepseek.com/"


class WebAIError(RuntimeError):
    """网页版自动分析失败；``need_login=True`` 表示卡在首次登录。"""

    def __init__(self, message: str, *, need_login: bool = False):
        super().__init__(message)
        self.need_login = need_login


def _env_number(name: str, default: float, minimum: float = 1.0) -> float:
    """读取可覆盖的环境变量，解析失败回退默认值；测试用短超时避免卡住。"""
    try:
        return max(minimum, float(os.getenv(name, str(default))))
    except ValueError:
        return default


def profile_dir() -> Path:
    """浏览器登录态目录：只存在本机用户配置目录，不写入仓库。"""
    override = os.getenv("EASYBOM_WEB_PROFILE", "").strip()
    path = Path(override) if override else userconfig.config_path().parent / "web_profile"
    path.mkdir(parents=True, exist_ok=True)
    return path


def browser_available() -> bool:
    """页面用来显示提示：是否已经装好 playwright。"""
    try:
        import playwright  # noqa: F401
        return True
    except Exception:
        return False


def _launch_browser(playwright: Any, *, headless: bool) -> Any:
    """优先用系统已装的 Edge/Chrome，其次才回退 Playwright 自带内核。"""
    kwargs = dict(
        user_data_dir=str(profile_dir()),
        headless=headless,
        args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
    )
    errors: List[str] = []
    preferred = os.getenv("EASYBOM_WEB_CHANNEL", "").strip()
    channels = (preferred,) if preferred else ("msedge", "chrome")
    for channel in channels:
        try:
            return playwright.chromium.launch_persistent_context(channel=channel, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 记录后尝试下一个通道
            errors.append(f"{channel}:{type(exc).__name__}")
    if not preferred:
        try:
            return playwright.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"chromium:{type(exc).__name__}")
    raise WebAIError(
        "没找到可用浏览器。请安装 Microsoft Edge / Google Chrome，"
        "或执行 `python -m playwright install chromium` 后重试。"
    )


def _visible_input(page: Any) -> Optional[Any]:
    """找聊天输入框：新版 DeepSeek 可能是 textarea 或 contenteditable。"""
    for selector in ("textarea", "div[contenteditable='true']", "[role='textbox']"):
        loc = page.locator(selector)
        try:
            count = min(loc.count(), 4)
        except Exception:
            count = 0
        for index in range(count):
            el = loc.nth(index)
            try:
                if el.is_visible():
                    return el
            except Exception:
                continue
    return None


def _page_text(page: Any) -> str:
    try:
        return page.locator("body").inner_text(timeout=2000)
    except Exception:
        return ""


def _is_login_page(page: Any) -> bool:
    """登录页判定：URL 带 sign_in 或页面出现验证码/密码登录文案。"""
    url = (getattr(page, "url", "") or "").lower()
    if "sign_in" in url or "/login" in url:
        return True
    text = _page_text(page)
    if not text:
        return False
    login_words = ("发送验证码" in text) or ("密码登录" in text)
    chat_words = ("给 DeepSeek 发送消息" in text) or ("开启新对话" in text) or ("Message DeepSeek" in text)
    return login_words and not chat_words


def _start_new_chat(page: Any, home_url: str = DEEPSEEK_URL) -> None:
    """尽量开一个新对话，避免旧对话里的表格被误当成本次回复。"""
    for label in ("开启新对话", "新对话", "New chat"):
        try:
            loc = page.get_by_text(label, exact=False)
            if loc.count():
                loc.first.click(timeout=2500)
                page.wait_for_timeout(900)
                return
        except Exception:
            continue
    # 已经在首页/新对话页时不要无谓地刷新：刷新会打断刚渲染好的输入框
    try:
        from urllib.parse import urlparse

        path = (urlparse(page.url).path or "/").strip()
        if path in ("", "/"):
            return
    except Exception:
        pass
    try:
        page.goto(home_url, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        pass


# 把回复里的 HTML 表格还原成 Markdown 管道表：DeepSeek 最终渲染成 <table>，
# 直接 inner_text 会丢掉竖线，parse_audit_table 就认不出来了。
_EXTRACT_JS = r"""
(startIndex) => {
  let nodes = Array.from(document.querySelectorAll('.ds-markdown, .ds-markdown--block'));
  if (!nodes.length) nodes = Array.from(document.querySelectorAll('[class*="markdown"]'));
  const fresh = nodes.slice(Math.max(0, startIndex || 0));
  const out = [];
  function cellText(cell) {
    return (cell.innerText || cell.textContent || '')
      .replace(/\|/g, '\\|').replace(/\s+/g, ' ').trim();
  }
  function tableText(tbl) {
    const rows = Array.from(tbl.querySelectorAll('tr')).map(tr => {
      const cells = Array.from(tr.querySelectorAll('th,td')).map(cellText);
      return '| ' + cells.join(' | ') + ' |';
    });
    return '\n' + rows.join('\n') + '\n';
  }
  function walk(node) {
    if (node.nodeType === 3) { out.push(node.textContent || ''); return; }
    if (node.nodeType !== 1) return;
    const tag = node.tagName.toLowerCase();
    if (tag === 'table') { out.push(tableText(node)); return; }
    if (tag === 'br') { out.push('\n'); return; }
    if (tag === 'script' || tag === 'style' || tag === 'svg') return;
    const block = ['p','div','li','h1','h2','h3','h4','h5','pre','blockquote','section'].includes(tag);
    if (block) out.push('\n');
    for (const child of node.childNodes) walk(child);
    if (block) out.push('\n');
  }
  for (const node of fresh) { walk(node); out.push('\n'); }
  return {
    text: out.join('').replace(/\n{3,}/g, '\n\n').trim(),
    count: nodes.length
  };
}
"""


def _extract_reply(page: Any, start_index: int) -> Tuple[str, int]:
    try:
        data = page.evaluate(_EXTRACT_JS, start_index)
        return str(data.get("text") or ""), int(data.get("count") or 0)
    except Exception:
        return "", start_index


def _click_send_button(page: Any) -> bool:
    """Enter 没把消息发出去时的兜底：找页面右下角的发送按钮点一下。"""
    selectors = (
        "button[type='submit']",
        "button[aria-label*='发送']",
        "button[aria-label*='Send']",
        "[role='button'][aria-label*='发送']",
        "[role='button'][aria-label*='Send']",
        "[class*='send']",
    )
    for selector in selectors:
        try:
            loc = page.locator(selector).last
            if loc.count() and loc.is_visible():
                loc.click(timeout=2500)
                return True
        except Exception:
            continue
    # 再兜底：用脚本找输入框右下角带 SVG 的可点击小块
    try:
        clicked = page.evaluate(
            """() => {
              const all = Array.from(document.querySelectorAll('button, [role="button"], div'));
              for (let i = all.length - 1; i >= 0; i--) {
                const el = all[i];
                const r = el.getBoundingClientRect();
                if (r.width < 16 || r.height < 16) continue;
                if (r.bottom < window.innerHeight * 0.72 || r.right < window.innerWidth * 0.7) continue;
                if (!el.querySelector('svg')) continue;
                el.click();
                return true;
              }
              return false;
            }"""
        )
        return bool(clicked)
    except Exception:
        return False


def _fill_prompt(page: Any, input_box: Any, prompt: str) -> None:
    input_box.click()
    tag = input_box.evaluate("el => (el.tagName || '').toLowerCase()")
    if tag == "textarea":
        input_box.fill(prompt)
    else:
        page.keyboard.press("Control+A")
        page.keyboard.type(prompt, delay=0)
    page.wait_for_timeout(350)


def _input_still_has(page: Any, input_box: Any, prompt: str) -> bool:
    """发送后输入框清空说明已经发出；DeepSeek 发送后会清空输入框。"""
    try:
        tag = input_box.evaluate("el => (el.tagName || '').toLowerCase()")
        value = input_box.input_value() if tag == "textarea" else input_box.inner_text()
        return bool(value and value.strip()[:40] == prompt.strip()[:40])
    except Exception:
        return False


def analyze_with_deepseek_web(
    prompt: str,
    *,
    timeout_s: Optional[float] = None,
    login_wait_s: Optional[float] = None,
    headless: Optional[bool] = None,
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """把提示词发进 DeepSeek 网页版，返回 ``{text, rows, elapsed}``。

    首次没有登录态时会启动有界面的浏览器并等待用户登录（最长 ``login_wait_s`` 秒），
    登录态保存在本机 profile，下次直接进入对话页。解析不到八列表直接抛 ``WebAIError``，
    不返回空表假装成功。
    """
    if not (prompt or "").strip():
        raise WebAIError("没有可发给 DeepSeek 的提示词（本地规则未发现问题）。")
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        raise WebAIError(
            "网页版自动分析组件还没安装：请在项目目录执行 `pip install playwright`"
            "（或重新运行安装脚本），也可以先用 ① 离线规则或 ③ 自带 Key 联网。"
        ) from exc

    if timeout_s is None:
        timeout_s = _env_number("EASYBOM_WEB_TIMEOUT", 240.0, 5.0)
    if login_wait_s is None:
        login_wait_s = _env_number("EASYBOM_WEB_LOGIN_WAIT", 180.0, 1.0)
    if headless is None:
        headless = os.getenv("EASYBOM_WEB_HEADLESS", "").strip().lower() in ("1", "true", "yes")
    stable_s = _env_number("EASYBOM_WEB_STABLE", 4.0, 0.2)
    open_wait_s = _env_number("EASYBOM_WEB_OPEN_WAIT", 2.5, 0.0)
    url = os.getenv("EASYBOM_WEB_URL", "").strip() or DEEPSEEK_URL
    notify = progress or (lambda _message: None)
    started = time.time()

    with sync_playwright() as playwright:
        context = _launch_browser(playwright, headless=headless)
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.set_default_timeout(12000)
            notify("正在打开 DeepSeek 网页版…")
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            # 留一点时间给 SPA 重定向到 /sign_in 或渲染输入框
            if open_wait_s:
                page.wait_for_timeout(int(open_wait_s * 1000))

            if _is_login_page(page):
                notify("首次使用请在打开的浏览器窗口里登录 DeepSeek（只需一次）…")
                login_deadline = time.time() + login_wait_s
                while time.time() < login_deadline:
                    page.wait_for_timeout(1000)
                    if not _is_login_page(page):
                        # 页面已离开登录页，再确认输入框是否渲染出来
                        for _ in range(10):
                            if _visible_input(page) is not None:
                                break
                            page.wait_for_timeout(700)
                        if _visible_input(page) is not None:
                            break
                else:
                    raise WebAIError(
                        "等待 DeepSeek 登录超时。已打开登录窗口，请重新点「AI 分析」"
                        "并在弹出的浏览器里完成登录（只需登录一次，之后会自动复用）。",
                        need_login=True,
                    )
                notify("登录成功，正在发送审计提示词…")
            else:
                notify("正在发送审计提示词…")

            # 等输入框出现；部分页面先跳首页再渲染编辑器
            input_box = None
            input_deadline = time.time() + min(20.0, max(5.0, timeout_s))
            while time.time() < input_deadline:
                input_box = _visible_input(page)
                if input_box is not None:
                    break
                page.wait_for_timeout(700)
            if input_box is None:
                raise WebAIError("DeepSeek 页面已打开，但没找到输入框（页面结构可能改版或加载超时）。请重试，或改用 ③ 自带 Key 联网。")

            _start_new_chat(page, url)
            input_box = None
            for _ in range(12):
                input_box = _visible_input(page)
                if input_box is not None:
                    break
                page.wait_for_timeout(600)
            if input_box is None:
                raise WebAIError("DeepSeek 新对话页面没加载出输入框，请稍后重试。")

            before_count = page.locator(".ds-markdown, .ds-markdown--block, [class*='markdown']").count()
            _fill_prompt(page, input_box, prompt)
            sent_at = time.time()
            page.keyboard.press("Enter")
            page.wait_for_timeout(1800)

            if _input_still_has(page, input_box, prompt):
                # 1) Enter 没发出去：尝试点右下角发送按钮
                _click_send_button(page)
                page.wait_for_timeout(1500)
            if _input_still_has(page, input_box, prompt):
                # 2) 有些版本是 Ctrl+Enter / 再按一次 Enter
                page.keyboard.press("Control+Enter")
                page.wait_for_timeout(1200)
            if _input_still_has(page, input_box, prompt):
                page.keyboard.press("Enter")
                page.wait_for_timeout(1200)

            # 回复等待单独计时：浏览器冷启动、首次登录可能很慢，不应挤掉 AI 生成回复的等待时间
            reply_deadline = time.time() + timeout_s
            notify("DeepSeek 正在分析，等回复生成完会自动抓取表格…")
            last_text = ""
            last_change = time.time()
            found_rows: List[Dict[str, str]] = []
            got_reply = False
            while time.time() < reply_deadline - 1:
                page.wait_for_timeout(1500)
                text, count = _extract_reply(page, before_count)
                if count > before_count and text:
                    got_reply = True
                if text and text != last_text:
                    last_text = text
                    last_change = time.time()
                    found_rows = parse_audit_table(text)
                stable = time.time() - last_change
                if found_rows and stable >= stable_s:
                    break
                # 回复已完整但没有表格：等稳定久一点再判失败，避免生成中误判
                if got_reply and not found_rows and stable >= max(stable_s * 2, 6.0):
                    break
                if _input_still_has(page, input_box, prompt) and not got_reply and time.time() - sent_at > 25:
                    # 还没发出去且已超 25 秒：再点一次发送按钮
                    _click_send_button(page)

            if not got_reply:
                if _input_still_has(page, input_box, prompt):
                    raise WebAIError("提示词没能发出去（可能页面按钮改版），请重试一次，或改用 ③ 自带 Key 联网。")
                raise WebAIError("发送提示词后没等到 DeepSeek 回复（可能网络较慢或页面改版），请重试一次。")
            rows = parse_audit_table(last_text)
            if not rows:
                raise WebAIError("DeepSeek 回复了，但内容里没找到标准八列表格；请重试一次，或改用 ③ 自带 Key 联网。")
            return {
                "text": last_text,
                "rows": rows,
                "elapsed": round(time.time() - started, 1),
            }
        finally:
            try:
                context.close()
            except Exception:
                pass
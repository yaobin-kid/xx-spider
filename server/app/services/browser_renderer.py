"""可选的内置浏览器渲染器（Playwright）。

FlareSolverr 是外部服务；Playwright 在应用进程内直接驱动 Chromium，
与 FlareSolverr 互为补充：两者都不可用时给出明确的安装/配置提示。
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Cloudflare 挑战页特征，用于等待挑战通过
_CF_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "checking your browser before accessing",
    "_cf_chl_opt",
    "attention required! | cloudflare",
)

_INSTALL_HINT = "未安装 Playwright：请执行 pip install playwright && playwright install chromium"
_BROWSER_HINT = "Playwright 浏览器内核未安装：请执行 playwright install chromium"
_DRIVER_HINT = (
    "Playwright 驱动无法启动：系统缺少运行库（如 libatomic.so.1）。"
    "请执行 playwright install --with-deps chromium，或在容器内 apt-get install -y libatomic1"
)


@dataclass
class RenderedPage:
    html: str
    cookies: dict[str, str]
    user_agent: str
    # 未被点中的点击规则（不影响整体结果，但值得告诉用户）
    click_failed: list[str] = field(default_factory=list)


async def _wait_cf_challenge(page: Any, timeout_ms: int) -> None:
    """若当前是 Cloudflare 挑战页，最多等待一段时间让其自动通过。"""
    deadline = time.monotonic() + min(timeout_ms / 1000.0, 20.0)
    while time.monotonic() < deadline:
        try:
            content = (await page.content()).lower()
        except Exception:  # noqa: BLE001 - 页面切换中，稍后重试
            content = ""
        if not any(marker in content for marker in _CF_MARKERS):
            return
        await page.wait_for_timeout(1000)


async def _run_click_steps(page: Any, steps: list[dict[str, Any]]) -> list[str]:
    """按顺序执行多条点击规则，返回失败信息（单条失败不中断后续规则）。"""
    failed: list[str] = []
    for step in steps:
        selector = str(step.get("selector") or "").strip()
        if not selector:
            continue
        try:
            await page.click(selector, timeout=8000)
        except Exception as exc:  # noqa: BLE001 - 单条点不到不影响后续规则
            failed.append(f"{selector}: {exc}")
            continue
        wait_ms = max(200, int(step.get("waitMs") or 800))
        await page.wait_for_timeout(wait_ms)
        sleep_ms = max(0, int(step.get("sleepMs") or 0))
        if sleep_ms > 0:
            await page.wait_for_timeout(sleep_ms)
    return failed


def playwright_available() -> bool:
    """Playwright 包是否可导入（不检查浏览器内核是否已下载）。"""
    try:
        import playwright  # noqa: F401
    except Exception:  # noqa: BLE001 - 依赖缺失时降级
        return False
    return True


def format_page_script_error(exc: Exception) -> str:
    """把 Playwright 的 JS 异常翻译成脚本行号和可操作的修复建议。"""
    raw = str(exc)
    message = raw.split(" at ", 1)[0].removeprefix("Page.evaluate:").strip()
    match = re.search(r"<anonymous>:(\d+):(\d+)", raw)
    location = ""
    if match:
        # 包装器第一行是 async () => {，所以浏览器行号减 1 才是用户脚本行号
        location = f"（脚本第 {max(1, int(match.group(1)) - 1)} 行）"
    if "Cannot read properties of null" in message and "reading 'click'" in message:
        return (
            f"JS 预处理执行失败{location}：没有找到要点击的元素，不能直接对 null 调用 click()。"
            "请改成 document.querySelector('选择器')?.click()，"
            "或改用上面的「渲染后自动点击」规则。"
        )
    if "Cannot read properties of null" in message:
        return (
            f"JS 预处理执行失败{location}：选择器没有匹配到元素。"
            "读取属性或调用方法前请使用可选链（?.）或先判断元素是否存在。"
        )
    return f"JS 预处理执行失败{location}: {message}"


async def render_with_playwright(
    url: str,
    *,
    proxy_url: str = "",
    timeout_ms: int = 45000,
    user_agent: str = DEFAULT_UA,
    cookies: dict[str, str] | None = None,
    click_steps: list[dict[str, Any]] | None = None,
    page_script: str = "",
) -> RenderedPage:
    """用 Chromium 打开页面，等 DOM 渲染完成后返回 HTML、Cookie 与 UA。

    为了降低 Cloudflare 人机检测命中率：关闭自动化特征、带上已有 Cookie/UA、
    并等待挑战页自动通过。

    ``click_steps`` 为点击规则列表（selector / waitMs / sleepMs）。多条规则按顺序
    执行，**全部执行完才取最终 DOM** —— 有些站点要连点几次（先展开、再切 tab）才能
    让剧照插进页面。

    ``page_script`` 为 JS 预处理脚本：点击规则全部执行完后在页面里跑一遍（支持
    await），用它改写 DOM（删除干扰节点、合并结构、补出可被选择器命中的元素），
    跑完再取最终 HTML。脚本抛错会直接失败，避免拿着半成品 DOM 继续解析。
    """
    steps = [step for step in (click_steps or []) if str(step.get("selector") or "").strip()]
    script = (page_script or "").strip()
    if not playwright_available():
        raise RuntimeError(_INSTALL_HINT)
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:  # noqa: BLE001 - 依赖缺失时降级
        raise RuntimeError(_INSTALL_HINT) from exc

    launch_kwargs: dict[str, Any] = {
        "headless": True,
        "args": [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            # 关闭 AutomationControlled 特征，减少被识别为自动化浏览器
            "--disable-blink-features=AutomationControlled",
        ],
    }
    if proxy_url:
        launch_kwargs["proxy"] = {"server": proxy_url}

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**launch_kwargs)
            try:
                context = await browser.new_context(
                    user_agent=user_agent,
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    viewport={"width": 1366, "height": 768},
                    extra_http_headers={
                        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    },
                )
                await context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                )
                if cookies:
                    parsed = urlparse(url)
                    origin = f"{parsed.scheme}://{parsed.netloc}"
                    try:
                        await context.add_cookies(
                            [{"name": k, "value": v, "url": origin} for k, v in cookies.items()]
                        )
                    except Exception:  # noqa: BLE001 - Cookie 不合规时忽略
                        pass
                page = await context.new_page()
                await page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                await _wait_cf_challenge(page, timeout_ms)
                try:
                    # 等异步数据加载完；长轮询页面等不到 networkidle 时直接取当前 DOM
                    await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15000))
                except Exception:  # noqa: BLE001 - 超时后仍继续取内容
                    pass
                failed: list[str] = []
                if steps:
                    failed = await _run_click_steps(page, steps)
                    if failed and len(failed) >= len(steps):
                        raise RuntimeError("点击规则全部失败：" + "；".join(failed))
                    if failed:
                        logger.warning("部分点击规则未命中：%s", "；".join(failed))
                if script:
                    try:
                        # 用户脚本按“函数体”执行：可以直接写语句，也可以用 await
                        await page.evaluate(f"async () => {{\n{script}\n}}")
                    except Exception as exc:  # noqa: BLE001 - 转成可读错误交给前台
                        raise RuntimeError(format_page_script_error(exc)) from exc
                html = await page.content()
                cookies_map = {c["name"]: c["value"] for c in await context.cookies()}
                ua = await page.evaluate("navigator.userAgent") or user_agent
                return RenderedPage(
                    html=html, cookies=cookies_map, user_agent=str(ua), click_failed=failed
                )
            finally:
                await browser.close()
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
        message = str(exc)
        if "Executable doesn't exist" in message or "playwright install" in message:
            raise RuntimeError(_BROWSER_HINT) from exc
        # 驱动进程起不来（缺系统库）时，Playwright 只会抛出底层管道错误，这里翻译成可操作的提示
        if (
            "libatomic" in message
            or "Connection closed" in message
            or "unable to perform operation" in message
        ):
            raise RuntimeError(_DRIVER_HINT) from exc
        raise RuntimeError(f"Playwright 渲染失败: {message}") from exc

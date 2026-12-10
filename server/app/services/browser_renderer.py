"""可选的内置浏览器渲染器（Playwright）。

FlareSolverr 是外部服务；Playwright 在应用进程内直接驱动 Chromium，
与 FlareSolverr 互为补充：两者都不可用时给出明确的安装/配置提示。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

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


def playwright_available() -> bool:
    """Playwright 包是否可导入（不检查浏览器内核是否已下载）。"""
    try:
        import playwright  # noqa: F401
    except Exception:  # noqa: BLE001 - 依赖缺失时降级
        return False
    return True


async def render_with_playwright(
    url: str,
    *,
    proxy_url: str = "",
    timeout_ms: int = 45000,
    user_agent: str = DEFAULT_UA,
    cookies: dict[str, str] | None = None,
) -> RenderedPage:
    """用 Chromium 打开页面，等 DOM 渲染完成后返回 HTML、Cookie 与 UA。

    为了降低 Cloudflare 人机检测命中率：关闭自动化特征、带上已有 Cookie/UA、
    并等待挑战页自动通过。
    """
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
                html = await page.content()
                cookies_map = {c["name"]: c["value"] for c in await context.cookies()}
                ua = await page.evaluate("navigator.userAgent") or user_agent
                return RenderedPage(html=html, cookies=cookies_map, user_agent=str(ua))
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

"""可选的内置浏览器渲染器（Playwright）。

FlareSolverr 是外部服务；Playwright 在应用进程内直接驱动 Chromium，
与 FlareSolverr 互为补充：两者都不可用时给出明确的安装/配置提示。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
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
) -> RenderedPage:
    """用 Chromium 打开页面，等 DOM 渲染完成后返回 HTML、Cookie 与 UA。"""
    if not playwright_available():
        raise RuntimeError(_INSTALL_HINT)
    try:
        from playwright.async_api import async_playwright
    except Exception as exc:  # noqa: BLE001 - 依赖缺失时降级
        raise RuntimeError(_INSTALL_HINT) from exc

    launch_kwargs: dict[str, Any] = {
        "headless": True,
        "args": ["--no-sandbox", "--disable-dev-shm-usage"],
    }
    if proxy_url:
        launch_kwargs["proxy"] = {"server": proxy_url}

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**launch_kwargs)
            try:
                context = await browser.new_context(user_agent=user_agent)
                page = await context.new_page()
                await page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
                try:
                    # 等异步数据加载完；长轮询页面等不到 networkidle 时直接取当前 DOM
                    await page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 15000))
                except Exception:  # noqa: BLE001 - 超时后仍继续取内容
                    pass
                html = await page.content()
                cookies = {c["name"]: c["value"] for c in await context.cookies()}
                ua = await page.evaluate("navigator.userAgent") or user_agent
                return RenderedPage(html=html, cookies=cookies, user_agent=str(ua))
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

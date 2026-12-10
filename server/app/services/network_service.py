"""Network proxy (HTTP/HTTPS/SOCKS5) and Cloudflare challenge bypass service."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

import httpx

from ..db import Database, utc_now_iso
from ..models import NetworkSettingsPayload
from ..security import mask_url_credentials, merge_preserving_secrets, redact_sensitive_config

logger = logging.getLogger(__name__)

NETWORK_SETTINGS_KEY = "network"
CF_CHALLENGE_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "checking your browser before accessing",
    "attention required! | cloudflare",
    "_cf_chl_opt",
)


def _is_cf_challenge(status_code: int, body: str) -> bool:
    if status_code in (403, 503):
        lower = body.lower()
        return any(marker in lower for marker in CF_CHALLENGE_MARKERS)
    return False


class NetworkService:
    """Manages global & per-site proxy settings, CF solver integration, and HTTP fetching."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._ensure_defaults()

    def _ensure_defaults(self) -> None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (NETWORK_SETTINGS_KEY,),
            ).fetchone()
            if row is None:
                defaults = NetworkSettingsPayload(
                    proxyUrl=os.environ.get("AVSPIDER_PROXY_URL", "").strip()
                ).model_dump()
                conn.execute(
                    "INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                    (NETWORK_SETTINGS_KEY, json.dumps(defaults, ensure_ascii=False), utc_now_iso()),
                )

    def get_raw_settings(self) -> dict[str, Any]:
        """Return full unredacted settings for server-internal use ONLY."""
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = ?",
                (NETWORK_SETTINGS_KEY,),
            ).fetchone()
            base = NetworkSettingsPayload().model_dump()
            if row:
                loaded = json.loads(row["value_json"])
                base.update(loaded)
            return base

    def get_sanitized_settings(self) -> dict[str, Any]:
        """Return redacted network settings safe for client API responses."""
        return redact_sensitive_config(self.get_raw_settings())

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Update network settings while preserving unedited masked secrets."""
        existing = self.get_raw_settings()
        merged = merge_preserving_secrets(existing, payload)
        validated = NetworkSettingsPayload.model_validate(merged).model_dump()
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO app_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (NETWORK_SETTINGS_KEY, json.dumps(validated, ensure_ascii=False), utc_now_iso()),
            )
        return self.get_sanitized_settings()

    def resolve_proxy_for_source(self, source_id: str | None = None) -> str:
        """Resolve site-specific proxy override or fall back to global proxy."""
        raw = self.get_raw_settings()
        if source_id:
            site_proxies = raw.get("siteProxies") or {}
            site_proxy = str(site_proxies.get(source_id, "")).strip()
            if site_proxy:
                return site_proxy
        return str(raw.get("proxyUrl", "")).strip() or os.environ.get("AVSPIDER_PROXY_URL", "").strip()

    def _bypass_proxy_for_media(self, source_id: str | None) -> bool:
        """图片资源是否直连：按自定义采集源自己的网络设置决定。"""
        if not source_id:
            return False
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT definition_json FROM custom_sources WHERE id = ?", (source_id,)
            ).fetchone()
        if not row:
            return False
        try:
            definition = json.loads(row["definition_json"] or "{}")
        except json.JSONDecodeError:
            return False
        network = definition.get("network")
        if not isinstance(network, dict):
            return False
        # 勾选了“图片直连”，或者该源整体不使用代理时，图片都不走代理
        return bool(network.get("bypassProxyForMedia")) or not bool(network.get("useProxy", True))

    def build_scrape_context(
        self,
        *,
        source_id: str,
        requires_proxy: bool = True,
        requires_cf_bypass: bool = False,
    ) -> dict[str, Any]:
        """Build the Section 6.1.2 `context` object passed to scraper plugins."""
        raw = self.get_raw_settings()
        cf = raw.get("cfBypass") or {}
        proxy_url = self.resolve_proxy_for_source(source_id) if requires_proxy else ""
        solver_url = str(cf.get("solverUrl", "")).strip()
        return {
            "proxyUrl": proxy_url,
            "cfBypass": {
                # 只要配置了 FlareSolverr 地址就启用，避免“已配置却未参与过墙”
                "enabled": bool(cf.get("enabled", False) or requires_cf_bypass or solver_url),
                "solverUrl": str(cf.get("solverUrl", "")),
                "cookies": dict(cf.get("cookies") or {}),
                "userAgent": str(cf.get("userAgent", "")),
                "retries": int(cf.get("retries", 2)),
            },
            "timeoutMs": int(raw.get("timeoutMs", 20000)),
        }

    def _persist_cf_session(self, cookies: dict[str, str], user_agent: str | None = None) -> None:
        if not cookies and not user_agent:
            return
        raw = self.get_raw_settings()
        cf = dict(raw.get("cfBypass") or {})
        merged_cookies = dict(cf.get("cookies") or {})
        merged_cookies.update(cookies)
        cf["cookies"] = merged_cookies
        if user_agent:
            cf["userAgent"] = user_agent
        raw["cfBypass"] = cf
        with self.db.session() as conn:
            conn.execute(
                "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE key = ?",
                (json.dumps(raw, ensure_ascii=False), utc_now_iso(), NETWORK_SETTINGS_KEY),
            )

    def persist_cf_session(self, cookies: dict[str, str], user_agent: str | None = None) -> None:
        """公开入口：把渲染拿到的 Cookie/UA 持久化，供后续直接请求复用。"""
        self._persist_cf_session(cookies, user_agent)

    async def solve_with_flaresolverr(
        self,
        url: str,
        *,
        solver_url: str,
        proxy_url: str = "",
        timeout_ms: int = 45000,
    ) -> tuple[str, dict[str, str], str]:
        """Call FlareSolverr /v1 API to bypass Cloudflare challenge and capture cookies/UA."""
        payload: dict[str, Any] = {
            "cmd": "request.get",
            "url": url,
            "maxTimeout": max(timeout_ms, 30000),
        }
        if proxy_url:
            payload["proxy"] = {"url": proxy_url}

        async with httpx.AsyncClient(timeout=max(timeout_ms / 1000.0, 35.0)) as client:
            resp = await client.post(solver_url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        if data.get("status") != "ok":
            raise RuntimeError(f"CF 求解失败: {data.get('message', 'unknown error')}")

        solution = data.get("solution") or {}
        html = str(solution.get("response", ""))
        user_agent = str(solution.get("userAgent", ""))
        cookies_dict: dict[str, str] = {}
        for c in solution.get("cookies") or []:
            if isinstance(c, dict) and c.get("name"):
                cookies_dict[str(c["name"])] = str(c.get("value", ""))

        self._persist_cf_session(cookies_dict, user_agent or None)
        return html, cookies_dict, user_agent

    async def fetch_bytes(
        self,
        url: str,
        *,
        source_id: str | None = None,
        referer: str = "",
        timeout_ms: int | None = None,
        retries: int | None = None,
    ) -> tuple[bytes, str | None]:
        """Download binary asset (e.g. cover image) using configured proxy & CF cookies."""
        raw = self.get_raw_settings()
        cf = raw.get("cfBypass") or {}
        effective_timeout = timeout_ms or int(raw.get("timeoutMs", 20000))
        timeout_sec = max(effective_timeout / 1000.0, 3.0)
        retries = max(int(retries if retries is not None else cf.get("retries", 2)), 1)

        # 按采集源设置决定首选通道（直连还是代理），另一条作为兜底：
        # 代理没通或图床在本地直连超时，都能自动换另一条路重试
        source_proxy = self.resolve_proxy_for_source(source_id)
        direct_first = self._bypass_proxy_for_media(source_id) or not source_proxy
        proxy_candidates: list[str] = [""] if direct_first else [source_proxy]
        other = source_proxy if direct_first else ""
        if other:
            proxy_candidates.append(other)

        last_exc: Exception | None = None
        last_channel = ""
        for proxy_url in proxy_candidates:
            last_channel = (
                # 只隐藏代理里的账号密码，保留主机端口，便于排查是哪条通道不通
                f"代理 {re.sub(r'//[^/@]+@', '//***@', proxy_url)}" if proxy_url else "直连"
            )
            headers: dict[str, str] = {}
            if cf.get("userAgent"):
                headers["User-Agent"] = str(cf["userAgent"])
            if referer:
                headers["Referer"] = referer
            cookies = dict(cf.get("cookies") or {})

            for _ in range(retries):
                try:
                    client_kwargs: dict[str, Any] = {
                        # 连接阶段尽快失败，避免死通道把整次下载拖满超时
                        "timeout": httpx.Timeout(timeout_sec, connect=min(timeout_sec, 8.0)),
                        "follow_redirects": True,
                        "headers": headers,
                        "cookies": cookies,
                    }
                    if proxy_url:
                        client_kwargs["proxy"] = proxy_url
                    async with httpx.AsyncClient(**client_kwargs) as client:
                        resp = await client.get(url)
                        if (
                            _is_cf_challenge(resp.status_code, resp.text[:2000])
                            and str(cf.get("solverUrl") or "").strip()
                        ):
                            _, new_cookies, new_ua = await self.solve_with_flaresolverr(
                                referer or url,
                                solver_url=str(cf["solverUrl"]),
                                proxy_url=proxy_url,
                                timeout_ms=int(raw.get("timeoutMs", 20000)),
                            )
                            cookies.update(new_cookies)
                            if new_ua:
                                headers["User-Agent"] = new_ua
                            continue
                        resp.raise_for_status()
                        return resp.content, resp.headers.get("content-type")
                except Exception as exc:
                    last_exc = exc
        # httpx 的超时异常 str() 往往为空，带上类型名才能看出是连接超时还是读取超时
        reason = f"{type(last_exc).__name__}: {last_exc}" if last_exc else "未知错误"
        raise RuntimeError(f"拉取资源失败 ({url}, {last_channel}): {reason}")

    async def fetch_text(
        self,
        url: str,
        *,
        source_id: str | None = None,
        referer: str = "",
    ) -> str:
        """Fetch HTML/text page using configured proxy, retries, and CF solver fallback."""
        raw = self.get_raw_settings()
        proxy_url = self.resolve_proxy_for_source(source_id)
        cf = raw.get("cfBypass") or {}
        timeout_sec = max(int(raw.get("timeoutMs", 20000)) / 1000.0, 5.0)
        retries = max(int(cf.get("retries", 2)), 1)

        headers: dict[str, str] = {}
        if cf.get("userAgent"):
            headers["User-Agent"] = str(cf["userAgent"])
        if referer:
            headers["Referer"] = referer
        cookies = dict(cf.get("cookies") or {})

        last_exc: Exception | None = None
        for _ in range(retries):
            try:
                client_kwargs: dict[str, Any] = {
                    "timeout": timeout_sec,
                    "follow_redirects": True,
                    "headers": headers,
                    "cookies": cookies,
                }
                if proxy_url:
                    client_kwargs["proxy"] = proxy_url
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.get(url)
                    if _is_cf_challenge(resp.status_code, resp.text):
                        if str(cf.get("solverUrl") or "").strip():
                            html, _, _ = await self.solve_with_flaresolverr(
                                url,
                                solver_url=str(cf["solverUrl"]),
                                proxy_url=proxy_url,
                                timeout_ms=int(raw.get("timeoutMs", 20000)),
                            )
                            return html
                    resp.raise_for_status()
                    return resp.text
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"抓取页面失败 ({url}): {last_exc}")

    def record_auto_scrape_result(self, message: str) -> None:
        """Persist timestamp and summary of the latest scheduled scrape run."""
        raw = self.get_raw_settings()
        raw["lastAutoScrapeAt"] = utc_now_iso()
        raw["lastAutoScrapeMessage"] = message
        with self.db.session() as conn:
            conn.execute(
                "UPDATE app_settings SET value_json = ?, updated_at = ? WHERE key = ?",
                (json.dumps(raw, ensure_ascii=False), utc_now_iso(), NETWORK_SETTINGS_KEY),
            )

    async def test_proxy(
        self,
        *,
        proxy_url: str | None = None,
        test_url: str = "https://www.gstatic.com/generate_204",
    ) -> dict[str, Any]:
        """Verify proxy connectivity (using candidate URL if provided, else saved proxy)."""
        candidate = (proxy_url or "").strip()
        if not candidate or "***" in candidate:
            candidate = self.resolve_proxy_for_source(None)
        if not candidate:
            return {
                "ok": False,
                "proxyUrlMasked": "",
                "latencyMs": 0,
                "statusCode": 0,
                "message": "未配置代理地址",
            }
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(
                proxy=candidate, timeout=12.0, follow_redirects=True
            ) as client:
                resp = await client.get(test_url)
            latency_ms = int((time.perf_counter() - started) * 1000)
            ok = resp.status_code < 500
            return {
                "ok": ok,
                "proxyUrlMasked": mask_url_credentials(candidate),
                "latencyMs": latency_ms,
                "statusCode": resp.status_code,
                "message": f"代理连通正常（HTTP {resp.status_code}，耗时 {latency_ms} ms）"
                if ok
                else f"代理返回异常状态码 HTTP {resp.status_code}",
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "proxyUrlMasked": mask_url_credentials(candidate),
                "latencyMs": latency_ms,
                "statusCode": 0,
                "message": f"代理连接失败: {exc}",
            }

    async def test_flaresolverr(self, *, solver_url: str | None = None) -> dict[str, Any]:
        """Verify FlareSolverr service reachability via sessions.list command."""
        raw = self.get_raw_settings()
        cf = raw.get("cfBypass") or {}
        candidate = (solver_url or "").strip()
        if not candidate or "***" in candidate:
            candidate = str(cf.get("solverUrl") or "").strip()
        if not candidate:
            return {
                "ok": False,
                "solverUrlMasked": "",
                "latencyMs": 0,
                "version": "",
                "message": "未配置 FlareSolverr 地址",
            }
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(candidate, json={"cmd": "sessions.list"})
                resp.raise_for_status()
                data = resp.json()
            latency_ms = int((time.perf_counter() - started) * 1000)
            ok = data.get("status") == "ok"
            version = str(data.get("version") or "")
            sessions = data.get("sessions") or []
            return {
                "ok": ok,
                "solverUrlMasked": mask_url_credentials(candidate),
                "latencyMs": latency_ms,
                "version": version,
                "sessionsCount": len(sessions) if isinstance(sessions, list) else 0,
                "message": (
                    f"FlareSolverr 正常（版本 {version or 'unknown'}，耗时 {latency_ms} ms）"
                    if ok
                    else f"FlareSolverr 返回错误: {data.get('message', 'unknown')}"
                ),
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "ok": False,
                "solverUrlMasked": mask_url_credentials(candidate),
                "latencyMs": latency_ms,
                "version": "",
                "message": f"FlareSolverr 连接失败: {exc}",
            }

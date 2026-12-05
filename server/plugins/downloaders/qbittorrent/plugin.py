"""qBittorrent WebUI API v2 downloader plugin conforming to Section 6.2."""

from __future__ import annotations

import base64
import re
from typing import Any

import httpx

BTIH_RE = re.compile(r"xt=urn:btih:([A-Za-z0-9]{32,40})", re.IGNORECASE)


def _extract_hash(magnet: str) -> str:
    m = BTIH_RE.search(magnet)
    if not m:
        return ""
    token = m.group(1)
    if len(token) == 32:
        try:
            return base64.b32decode(token.upper()).hex().lower()
        except Exception:
            pass
    return token.lower()


async def _login(client: httpx.AsyncClient, endpoint: str, username: str, password: str) -> None:
    resp = await client.post(
        f"{endpoint}/api/v2/auth/login",
        data={"username": username, "password": password},
    )
    resp.raise_for_status()
    if resp.text.strip() != "Ok.":
        raise RuntimeError(f"qBittorrent 登录失败: {resp.text.strip()}")


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Push magnet to qBittorrent with duplicate detection and session auto-relogin."""
    cfg = payload.get("config") or {}
    endpoint = str(cfg.get("endpoint") or "").rstrip("/")
    username = str(cfg.get("username") or "")
    password = str(cfg.get("password") or "")
    extra = cfg.get("extra") or {}
    timeout_sec = float(extra.get("timeoutSec", 15))
    category = str(extra.get("category", "avspider"))

    magnet = str(payload.get("magnet") or "").strip()
    save_path = str(payload.get("savePath") or "")
    info_hash = _extract_hash(magnet)

    if not endpoint:
        return {"success": False, "externalTaskId": "", "status": "failed", "message": "未配置 qBittorrent 地址"}

    async with httpx.AsyncClient(timeout=timeout_sec) as client:
        await _login(client, endpoint, username, password)

        # Idempotent duplicate check
        if info_hash:
            info_resp = await client.get(f"{endpoint}/api/v2/torrents/info", params={"hashes": info_hash})
            if info_resp.status_code == 403:
                await _login(client, endpoint, username, password)
                info_resp = await client.get(f"{endpoint}/api/v2/torrents/info", params={"hashes": info_hash})
            info_resp.raise_for_status()
            existing = info_resp.json()
            if isinstance(existing, list) and len(existing) > 0:
                return {
                    "success": True,
                    "externalTaskId": info_hash,
                    "status": "duplicate",
                    "message": "qBittorrent 中已存在相同任务",
                }

        form_data: dict[str, str] = {"urls": magnet}
        if save_path:
            form_data["savepath"] = save_path
        if category:
            form_data["category"] = category

        add_resp = await client.post(f"{endpoint}/api/v2/torrents/add", data=form_data)
        if add_resp.status_code == 403:
            await _login(client, endpoint, username, password)
            add_resp = await client.post(f"{endpoint}/api/v2/torrents/add", data=form_data)
        add_resp.raise_for_status()
        if "ok" not in add_resp.text.lower():
            return {
                "success": False,
                "externalTaskId": info_hash,
                "status": "failed",
                "message": f"qBittorrent 添加任务失败: {add_resp.text.strip()}",
            }

        return {
            "success": True,
            "externalTaskId": info_hash,
            "status": "queued",
            "message": "已推送至 qBittorrent 下载队列",
        }

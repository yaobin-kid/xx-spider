"""Aria2 JSON-RPC 2.0 downloader plugin conforming to Section 6.2."""

from __future__ import annotations

import base64
import re
import uuid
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


async def _rpc(
    client: httpx.AsyncClient, endpoint: str, method: str, params: list[Any]
) -> Any:
    resp = await client.post(
        endpoint,
        json={"jsonrpc": "2.0", "id": uuid.uuid4().hex[:8], "method": method, "params": params},
    )
    resp.raise_for_status()
    data = resp.json()
    if "error" in data and data["error"]:
        raise RuntimeError(f"Aria2 RPC 错误: {data['error'].get('message', data['error'])}")
    return data.get("result")


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Push magnet URI to Aria2 with InfoHash deduplication and timeout control."""
    cfg = payload.get("config") or {}
    endpoint = str(cfg.get("endpoint") or "").strip()
    extra = cfg.get("extra") or {}
    secret = str(extra.get("rpcSecret") or cfg.get("password") or "")
    timeout_sec = float(extra.get("timeoutSec", 15))

    magnet = str(payload.get("magnet") or "").strip()
    save_path = str(payload.get("savePath") or "")
    info_hash = _extract_hash(magnet)

    if not endpoint:
        return {"success": False, "externalTaskId": "", "status": "failed", "message": "未配置 Aria2 RPC 地址"}

    token_prefix = [f"token:{secret}"] if secret else []
    async with httpx.AsyncClient(timeout=timeout_sec) as client:
        # Check active and waiting tasks for duplicate InfoHash
        if info_hash:
            active = await _rpc(client, endpoint, "aria2.tellActive", [*token_prefix, ["gid", "infoHash"]])
            waiting = await _rpc(client, endpoint, "aria2.tellWaiting", [*token_prefix, 0, 200, ["gid", "infoHash"]])
            for item in [*(active or []), *(waiting or [])]:
                if str(item.get("infoHash") or "").lower() == info_hash:
                    return {
                        "success": True,
                        "externalTaskId": str(item.get("gid") or info_hash),
                        "status": "duplicate",
                        "message": "Aria2 中已存在相同任务",
                    }

        options: dict[str, Any] = {}
        if save_path:
            options["dir"] = save_path
        gid = await _rpc(client, endpoint, "aria2.addUri", [*token_prefix, [magnet], options])
        return {
            "success": True,
            "externalTaskId": str(gid or info_hash),
            "status": "queued",
            "message": "已推送至 Aria2 下载队列",
        }

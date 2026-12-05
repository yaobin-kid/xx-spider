"""Built-in mock downloader plugin for instant end-to-end local verification."""

from __future__ import annotations

import re
from typing import Any

BTIH_RE = re.compile(r"xt=urn:btih:([A-Za-z0-9]{32,40})", re.IGNORECASE)
_SEEN_HASHES: set[str] = set()


def _extract_hash(magnet: str) -> str:
    m = BTIH_RE.search(magnet)
    return m.group(1).lower() if m else magnet.lower()


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Simulate idempotent magnet push conforming to Section 6.2."""
    magnet = str(payload.get("magnet") or "")
    info_hash = _extract_hash(magnet)
    if info_hash in _SEEN_HASHES:
        return {
            "success": True,
            "externalTaskId": info_hash,
            "status": "duplicate",
            "message": "下载器中已存在相同任务",
        }
    _SEEN_HASHES.add(info_hash)
    return {
        "success": True,
        "externalTaskId": info_hash,
        "status": "queued",
        "message": f"已推送至内置模拟下载器 ({payload.get('savePath', '/downloads/media')})",
    }

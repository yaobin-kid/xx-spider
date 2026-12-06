"""Remote Xunlei / HTTP API downloader plugin conforming to POST /api/v1/downloads."""

from __future__ import annotations

import base64
import os
import re
from typing import Any

import httpx

BTIH_RE = re.compile(r"xt=urn:btih:([A-Za-z0-9]{32,40})", re.IGNORECASE)

STATUS_MAP = {
    "done": "completed",
    "completed": "completed",
    "complete": "completed",
    "finished": "completed",
    "running": "downloading",
    "downloading": "downloading",
    "active": "downloading",
    "failed": "failed",
    "error": "failed",
}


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


def _map_status(raw_status: str) -> str:
    return STATUS_MAP.get(raw_status.lower(), "queued")


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Push magnet via POST {endpoint}/api/v1/downloads with X-API-Key and duplicate check."""
    cfg = payload.get("config") or {}
    endpoint = str(cfg.get("endpoint") or os.environ.get("AVSPIDER_XL_ENDPOINT", "")).strip().rstrip("/")
    api_key = str(cfg.get("apiKey") or os.environ.get("AVSPIDER_XL_API_KEY", "")).strip()
    timeout_sec = float(cfg.get("timeoutSec", 15) or 15)

    magnet = str(payload.get("magnet") or "").strip()
    info_hash = _extract_hash(magnet)

    if not endpoint:
        return {
            "success": False,
            "externalTaskId": "",
            "status": "failed",
            "message": "未配置远程下载 API 地址",
        }
    if not magnet:
        return {
            "success": False,
            "externalTaskId": "",
            "status": "failed",
            "message": "缺少磁力链接",
        }

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["X-API-Key"] = api_key

    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True) as client:
        # Idempotent duplicate check against existing jobs
        if info_hash:
            try:
                list_resp = await client.get(
                    f"{endpoint}/api/v1/downloads",
                    headers=headers,
                    timeout=min(timeout_sec, 5.0),
                )
                if list_resp.is_success:
                    list_data = list_resp.json()
                    jobs = list_data.get("data")
                    if isinstance(jobs, list):
                        for item in jobs:
                            if (
                                isinstance(item, dict)
                                and str(item.get("infohash") or "").lower() == info_hash
                                and str(item.get("status") or "").lower() not in ("canceled", "cancelled", "failed")
                            ):
                                return {
                                    "success": True,
                                    "externalTaskId": str(item.get("id") or info_hash),
                                    "status": "duplicate",
                                    "message": f"下载器中已存在相同任务（状态：{item.get('status')}）",
                                }
            except Exception:
                pass

        # Contract: source must be the magnet URI
        resp = await client.post(
            f"{endpoint}/api/v1/downloads",
            headers=headers,
            json={"source": magnet},
        )
        if not resp.is_success:
            return {
                "success": False,
                "externalTaskId": info_hash,
                "status": "failed",
                "message": f"远程下载器返回 HTTP {resp.status_code}: {resp.text[:200]}",
            }

        data = resp.json()
        if data.get("ok") is False:
            return {
                "success": False,
                "externalTaskId": info_hash,
                "status": "failed",
                "message": str(data.get("message") or data.get("detail") or "推送被拒绝"),
            }

        payload_data = data.get("data")
        job = payload_data if isinstance(payload_data, dict) else {}
        job_id = str(job.get("id") or info_hash)

        if data.get("duplicate") or job.get("duplicate"):
            return {
                "success": True,
                "externalTaskId": job_id,
                "status": "duplicate",
                "message": f"下载器中已存在相同任务（{job_id}）",
            }

        mapped_status = _map_status(str(job.get("status") or ""))
        return {
            "success": True,
            "externalTaskId": job_id,
            "status": mapped_status,
            "message": f"已推送至远程下载器 ({job_id})",
        }

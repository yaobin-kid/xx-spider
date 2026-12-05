"""Configurable CSS-selector HTML scraper plugin using Core Server proxy & CF context."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)
CF_MARKERS = ("just a moment...", "cf-browser-verification", "_cf_chl_opt")


async def _fetch_html(url: str, context: dict[str, Any]) -> str:
    proxy_url = str(context.get("proxyUrl") or "").strip()
    timeout_sec = max(int(context.get("timeoutMs") or 20000) / 1000.0, 5.0)
    cf = context.get("cfBypass") or {}
    headers = {}
    if cf.get("userAgent"):
        headers["User-Agent"] = str(cf["userAgent"])
    cookies = dict(cf.get("cookies") or {})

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
        body = resp.text
        if resp.status_code in (403, 503) and any(m in body.lower() for m in CF_MARKERS):
            if cf.get("enabled") and cf.get("solverUrl"):
                solver_payload: dict[str, Any] = {
                    "cmd": "request.get",
                    "url": url,
                    "maxTimeout": max(int(context.get("timeoutMs") or 30000), 30000),
                }
                if proxy_url:
                    solver_payload["proxy"] = {"url": proxy_url}
                async with httpx.AsyncClient(timeout=45.0) as solver_client:
                    s_resp = await solver_client.post(str(cf["solverUrl"]), json=solver_payload)
                    s_resp.raise_for_status()
                    s_data = s_resp.json()
                    if s_data.get("status") == "ok":
                        return str((s_data.get("solution") or {}).get("response") or "")
        resp.raise_for_status()
        return body


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Scrape list or detail pages based on CSS selectors in pluginConfig."""
    action = payload.get("action", "list")
    keyword = str(payload.get("keyword") or "").strip()
    page = int(payload.get("page") or 1)
    context = payload.get("context") or {}
    cfg = payload.get("pluginConfig") or {}

    if action == "detail":
        detail_url = str(payload.get("externalId") or "")
        if not detail_url.startswith("http"):
            return {"sourceId": "generic_html", "page": 1, "hasMore": False, "items": []}
        html = await _fetch_html(detail_url, context)
        soup = BeautifulSoup(html, "lxml")
        title_el = soup.select_one(cfg.get("titleSelector") or "h1")
        title = title_el.get_text(strip=True) if title_el else detail_url
        magnets = []
        for a in soup.select(cfg.get("magnetSelector") or "a[href^='magnet:']"):
            href = str(a.get("href") or "").strip()
            if href.startswith("magnet:"):
                magnets.append(
                    {
                        "uri": href,
                        "name": a.get_text(strip=True) or title,
                        "sizeText": "",
                        "sizeBytes": 0,
                    }
                )
        ext_id = hashlib.sha1(detail_url.encode("utf-8")).hexdigest()[:16]
        return {
            "sourceId": "generic_html",
            "page": 1,
            "hasMore": False,
            "items": [
                {
                    "externalId": ext_id,
                    "title": title,
                    "detailUrl": detail_url,
                    "detailHtml": html,
                    "coverUrl": "",
                    "coverReferer": detail_url,
                    "tags": [],
                    "magnets": magnets,
                }
            ],
        }

    template = (
        cfg.get("searchUrlTemplate")
        if keyword and cfg.get("searchUrlTemplate")
        else cfg.get("listUrlTemplate", "")
    )
    target_url = str(template).format(page=page, keyword=quote_plus(keyword))
    html = await _fetch_html(target_url, context)
    soup = BeautifulSoup(html, "lxml")
    items: list[dict[str, Any]] = []

    for node in soup.select(cfg.get("itemSelector") or ".movie-card"):
        try:
            title_el = node.select_one(cfg.get("titleSelector") or ".title")
            link_el = node.select_one(cfg.get("linkSelector") or "a")
            img_el = node.select_one(cfg.get("coverSelector") or "img")
            title = title_el.get_text(strip=True) if title_el else ""
            href = str(link_el.get("href") or "").strip() if link_el else ""
            detail_url = urljoin(target_url, href) if href else ""
            if not title:
                continue
            ext_id = (
                re.sub(r"[^A-Za-z0-9_-]+", "_", href.strip("/").split("/")[-1])
                if href
                else hashlib.sha1(title.encode("utf-8")).hexdigest()[:12]
            )
            cover_src = ""
            if img_el:
                cover_src = str(img_el.get("data-src") or img_el.get("src") or "").strip()
            cover_url = urljoin(target_url, cover_src) if cover_src else ""
            tags = [t.get_text(strip=True) for t in node.select(cfg.get("tagSelector") or ".tag")]
            magnets = []
            for m_el in node.select(cfg.get("magnetSelector") or "a[href^='magnet:']"):
                m_uri = str(m_el.get("href") or "").strip()
                if m_uri.startswith("magnet:"):
                    magnets.append({"uri": m_uri, "name": m_el.get_text(strip=True), "sizeText": "", "sizeBytes": 0})
            items.append(
                {
                    "externalId": ext_id,
                    "title": title,
                    "detailUrl": detail_url,
                    "coverUrl": cover_url,
                    "coverReferer": target_url,
                    "tags": [t for t in tags if t],
                    "magnets": magnets,
                }
            )
        except Exception as exc:
            logger.warning("单条HTML节点解析失败，已跳过: %s", exc)
            continue

    return {
        "sourceId": "generic_html",
        "page": page,
        "hasMore": len(items) > 0,
        "items": items,
    }

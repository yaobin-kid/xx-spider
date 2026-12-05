"""Built-in JavDB scraper plugin conforming to Section 6.1 protocol.

Supports scraping https://javdb.com/tags?c10=1 (or configured listPath / keyword search),
fetching detail pages for full tags, full cover, offline HTML snapshot, and all magnet links.
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

CF_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "checking your browser before accessing",
    "_cf_chl_opt",
)
SIZE_RE = re.compile(r"([\d.]+)\s*(TB|GB|MB|KB|B)", re.IGNORECASE)


def parse_size_to_bytes(meta_text: str) -> tuple[str, int]:
    """Extract human-readable size (e.g. '1.15GB') and byte count from magnet meta text."""
    match = SIZE_RE.search(meta_text)
    if not match:
        return "", 0
    val = float(match.group(1))
    unit = match.group(2).upper()
    scale = {
        "B": 1,
        "KB": 1024,
        "MB": 1024**2,
        "GB": 1024**3,
        "TB": 1024**4,
    }.get(unit, 1)
    return f"{match.group(1)} {unit}", int(val * scale)


def _parse_cookie_header(cookie_str: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            if k:
                cookies[k] = v.strip()
    return cookies


def _build_cookies(cfg: dict[str, Any], context: dict[str, Any]) -> dict[str, str]:
    merged: dict[str, str] = {}
    env_cookie = os.environ.get("AVSPIDER_JAVDB_COOKIE", "").strip()
    if env_cookie:
        merged.update(_parse_cookie_header(env_cookie))
    cf_cookies = (context.get("cfBypass") or {}).get("cookies") or {}
    if isinstance(cf_cookies, dict):
        merged.update({str(k): str(v) for k, v in cf_cookies.items() if v})
    cfg_cookie = str(cfg.get("cookie") or "").strip()
    if cfg_cookie:
        merged.update(_parse_cookie_header(cfg_cookie))
    # Ensure adult/zh defaults unless explicitly overridden
    merged.setdefault("over18", "1")
    merged.setdefault("locale", "zh")
    return merged


async def _fetch_html(url: str, cfg: dict[str, Any], context: dict[str, Any]) -> str:
    proxy_url = str(context.get("proxyUrl") or os.environ.get("AVSPIDER_PROXY_URL", "")).strip()
    timeout_sec = max(int(context.get("timeoutMs") or 20000) / 1000.0, 5.0)
    cf = context.get("cfBypass") or {}
    ua = str(
        cf.get("userAgent")
        or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    cookies = _build_cookies(cfg, context)
    retries = max(int(cf.get("retries", 2)), 1)

    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": str(cfg.get("baseUrl") or "https://javdb.com").rstrip("/") + "/",
    }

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
                body = resp.text
                if (
                    resp.status_code in (403, 503)
                    and any(marker in body.lower() for marker in CF_MARKERS)
                    and cf.get("enabled")
                    and cf.get("solverUrl")
                ):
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
                            sol = s_data.get("solution") or {}
                            for c in sol.get("cookies") or []:
                                if isinstance(c, dict) and c.get("name"):
                                    cookies[str(c["name"])] = str(c.get("value", ""))
                            return str(sol.get("response") or "")
                resp.raise_for_status()
                return body
        except Exception as exc:
            last_exc = exc
    raise RuntimeError(f"JavDB 请求失败 ({url}): {last_exc}")


def parse_list_html(html: str, base_url: str, max_items: int = 40) -> tuple[list[dict[str, Any]], bool]:
    """Parse movie cards and pagination flag from a JavDB list/tag/search page."""
    soup = BeautifulSoup(html, "lxml")
    items: list[dict[str, Any]] = []
    nodes = soup.select(".movie-list .item") or soup.select("div.item")
    if max_items > 0:
        nodes = nodes[:max_items]

    for node in nodes:
        try:
            link_el = node.select_one("a.box") or node.select_one("a")
            if not link_el:
                continue
            href = str(link_el.get("href") or "").strip()
            if not href:
                continue
            detail_url = urljoin(base_url, href)
            external_id = href.rstrip("/").split("/")[-1]
            if not external_id:
                continue

            title_el = node.select_one(".video-title")
            if title_el:
                title = " ".join(title_el.get_text(" ", strip=True).split())
            else:
                title = str(link_el.get("title") or external_id).strip()

            img_el = node.select_one("img")
            cover_raw = ""
            if img_el:
                cover_raw = str(img_el.get("data-src") or img_el.get("src") or "").strip()
            cover_url = urljoin(base_url, cover_raw) if cover_raw else ""

            list_tags = [
                t.get_text(strip=True)
                for t in node.select(".tags .tag")
                if t.get_text(strip=True)
            ]

            items.append(
                {
                    "externalId": external_id,
                    "title": title,
                    "detailUrl": detail_url,
                    "coverUrl": cover_url,
                    "coverReferer": detail_url,
                    "tags": list_tags,
                    "magnets": [],
                }
            )
        except Exception as exc:
            logger.warning("JavDB 列表条目解析失败，已跳过: %s", exc)
            continue

    has_more = soup.select_one("a.pagination-next") is not None
    return items, has_more


def parse_detail_html(html: str, detail_url: str, external_id: str, base_url: str) -> dict[str, Any]:
    """Parse full title, cover, all tags, and all magnet links from a JavDB detail page."""
    soup = BeautifulSoup(html, "lxml")

    h2_el = soup.select_one("h2.title.is-4") or soup.select_one(".current-title")
    title = " ".join(h2_el.get_text(" ", strip=True).split()) if h2_el else external_id

    cover_el = soup.select_one("img.video-cover") or soup.select_one(".column-video-cover img")
    cover_raw = ""
    if cover_el:
        cover_raw = str(cover_el.get("data-src") or cover_el.get("src") or "").strip()
    cover_url = urljoin(base_url, cover_raw) if cover_raw else ""

    tags: list[str] = []
    seen_tags: set[str] = set()
    for tag_el in soup.select(".panel-block .value a[href*='/tags']"):
        tag_text = tag_el.get_text(strip=True)
        if tag_text and tag_text not in seen_tags:
            seen_tags.add(tag_text)
            tags.append(tag_text)

    magnets: list[dict[str, Any]] = []
    seen_uris: set[str] = set()
    for mag_row in soup.select("#magnets-content .item"):
        a_el = mag_row.select_one("a[href^='magnet:']")
        if not a_el:
            continue
        uri = str(a_el.get("href") or "").strip()
        if not uri or uri in seen_uris:
            continue
        seen_uris.add(uri)

        name_el = mag_row.select_one(".name")
        meta_el = mag_row.select_one(".meta")
        file_name = name_el.get_text(" ", strip=True) if name_el else ""
        meta_text = meta_el.get_text(" ", strip=True) if meta_el else ""
        size_text, size_bytes = parse_size_to_bytes(meta_text)
        magnets.append(
            {
                "uri": uri,
                "name": file_name or meta_text,
                "sizeText": size_text or meta_text,
                "sizeBytes": size_bytes,
            }
        )

    # Fallback: capture any magnet links inside #magnets-content if row class differs
    if not magnets:
        for a_el in soup.select("#magnets-content a[href^='magnet:']"):
            uri = str(a_el.get("href") or "").strip()
            if uri and uri not in seen_uris:
                seen_uris.add(uri)
                magnets.append(
                    {
                        "uri": uri,
                        "name": a_el.get_text(" ", strip=True) or title,
                        "sizeText": "",
                        "sizeBytes": 0,
                    }
                )

    return {
        "externalId": external_id,
        "title": title,
        "detailUrl": detail_url,
        "detailHtml": html,
        "coverUrl": cover_url,
        "coverReferer": detail_url,
        "tags": tags,
        "magnets": magnets,
    }


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute JavDB list or detail scraping following Section 6.1 protocol."""
    action = payload.get("action", "list")
    keyword = str(payload.get("keyword") or "").strip()
    page = max(int(payload.get("page") or 1), 1)
    external_id = str(payload.get("externalId") or "").strip()
    context = payload.get("context") or {}
    cfg = payload.get("pluginConfig") or {}

    base_url = str(cfg.get("baseUrl") or "https://javdb.com").rstrip("/")

    if action == "detail":
        if not external_id:
            return {"sourceId": "javdb", "page": 1, "hasMore": False, "items": []}
        detail_url = (
            external_id
            if external_id.startswith("http")
            else f"{base_url}/v/{external_id.lstrip('/')}"
        )
        clean_id = detail_url.rstrip("/").split("/")[-1]
        html = await _fetch_html(detail_url, cfg, context)
        item = parse_detail_html(html, detail_url, clean_id, base_url)
        return {"sourceId": "javdb", "page": 1, "hasMore": False, "items": [item]}

    list_path = str(cfg.get("listPath") or "/tags?c10=1").strip()
    if keyword:
        target_url = f"{base_url}/search?q={quote_plus(keyword)}&f=all&page={page}"
    else:
        sep = "&" if "?" in list_path else "?"
        target_url = f"{urljoin(base_url + '/', list_path.lstrip('/'))}{sep}page={page}"

    html = await _fetch_html(target_url, cfg, context)
    max_items = int(cfg.get("maxItems") or 40)
    items, has_more = parse_list_html(html, base_url, max_items=max_items)
    return {
        "sourceId": "javdb",
        "page": page,
        "hasMore": has_more,
        "items": items,
    }

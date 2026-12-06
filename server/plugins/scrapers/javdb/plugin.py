"""Built-in JavDB scraper plugin conforming to Section 6.1 protocol.

Supports scraping https://javdb.com/tags/uncensored?c10=1&page=N (or configured listPath / search),
extracting structured metadata (code, releaseDate, duration, studio, rating, actors, tags),
all magnet links, and original detail URL without storing redundant detail HTML snapshots.
"""

from __future__ import annotations

import asyncio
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
SCORE_RE = re.compile(r"([\d.]+)\s*分")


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


def parse_rating_score(rating_text: str) -> float:
    """Extract numeric rating score (e.g. 2.67) from '2.67分, 由5人評價'."""
    match = SCORE_RE.search(rating_text)
    if not match:
        return 0.0
    try:
        return float(match.group(1))
    except ValueError:
        return 0.0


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
    attempts = max(retries, 3)
    for attempt in range(attempts):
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
                # JavDB 详情页并发稍高就会返回 429，按 Retry-After 或指数退避重试
                if resp.status_code == 429:
                    last_exc = RuntimeError("HTTP 429 Too Many Requests")
                    if attempt < attempts - 1:
                        retry_after = str(resp.headers.get("retry-after") or "").strip()
                        wait = float(retry_after) if retry_after.isdigit() else min(2.0 * (attempt + 1), 8.0)
                        await asyncio.sleep(wait)
                    continue
                if (
                    resp.status_code in (403, 503)
                    and any(marker in body.lower() for marker in CF_MARKERS)
                    and str(cf.get("solverUrl") or "").strip()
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
                            # 复用本次过墙得到的 Cookie/UA，避免后续页面重复求解
                            cf["cookies"] = dict(cookies)
                            if sol.get("userAgent"):
                                cf["userAgent"] = str(sol["userAgent"])
                            context["cfBypass"] = cf
                            return str(sol.get("response") or "")
                resp.raise_for_status()
                return body
        except httpx.TooManyRedirects:
            # JavDB 在 Cookie 失效/触发风控时会重定向到 /login 并形成循环
            last_exc = RuntimeError("JavDB 登录状态失效或触发风控（重定向到登录页），请更新插件 Cookie 后重试")
            break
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
            code = ""
            if title_el:
                code_el = title_el.select_one("strong")
                if code_el:
                    code = code_el.get_text(strip=True)
                full_title = " ".join(title_el.get_text(" ", strip=True).split())
                title = str(link_el.get("title") or "").strip() or full_title
            else:
                title = str(link_el.get("title") or external_id).strip()

            img_el = node.select_one("img")
            cover_raw = ""
            if img_el:
                cover_raw = str(img_el.get("data-src") or img_el.get("src") or "").strip()
            cover_url = urljoin(base_url, cover_raw) if cover_raw else ""

            score_el = node.select_one(".score .value")
            rating = " ".join(score_el.get_text(" ", strip=True).split()) if score_el else ""
            rating_score = parse_rating_score(rating)

            meta_el = node.select_one(".meta")
            release_date = meta_el.get_text(strip=True) if meta_el else ""

            list_tags = [
                t.get_text(strip=True)
                for t in node.select(".tags .tag")
                if t.get_text(strip=True)
            ]

            items.append(
                {
                    "externalId": external_id,
                    "title": title,
                    "code": code,
                    "releaseDate": release_date,
                    "rating": rating,
                    "ratingScore": rating_score,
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
    """Parse structured panel metadata (code, date, duration, studio, rating, tags, actors) and all magnets."""
    soup = BeautifulSoup(html, "lxml")

    current_el = soup.select_one("h2.title.is-4 .current-title") or soup.select_one(".current-title")
    h2_el = soup.select_one("h2.title.is-4")
    if current_el:
        title = " ".join(current_el.get_text(" ", strip=True).split())
    elif h2_el:
        title = " ".join(h2_el.get_text(" ", strip=True).split())
    else:
        title = external_id

    cover_el = soup.select_one("img.video-cover") or soup.select_one(".column-video-cover img")
    cover_raw = ""
    if cover_el:
        cover_raw = str(cover_el.get("data-src") or cover_el.get("src") or "").strip()
    cover_url = urljoin(base_url, cover_raw) if cover_raw else ""

    code = ""
    release_date = ""
    duration = ""
    studio = ""
    rating = ""
    rating_score = 0.0
    tags: list[str] = []
    actors: list[str] = []

    for blk in soup.select("nav.movie-panel-info .panel-block"):
        label_el = blk.select_one("strong")
        val_el = blk.select_one(".value")
        if not label_el or not val_el:
            continue
        label = label_el.get_text(strip=True).rstrip(":：")
        if label in ("番號", "番号", "識別碼", "识别码"):
            code = val_el.get_text(" ", strip=True)
        elif label in ("日期", "發行日期", "发行日期"):
            release_date = val_el.get_text(" ", strip=True)
        elif label in ("時長", "时长"):
            duration = val_el.get_text(" ", strip=True)
        elif label in ("片商", "發行商", "发行商"):
            studio = val_el.get_text(" ", strip=True)
        elif label in ("評分", "评分"):
            rating = " ".join(val_el.get_text(" ", strip=True).split())
            rating_score = parse_rating_score(rating)
        elif label in ("類別", "类别", "標籤", "标签"):
            seen_tags: set[str] = set()
            for tag_el in val_el.select("a"):
                t_text = tag_el.get_text(strip=True)
                if t_text and t_text not in seen_tags:
                    seen_tags.add(t_text)
                    tags.append(t_text)
        elif label in ("演員", "演员"):
            seen_actors: set[str] = set()
            for actor_el in val_el.select("a"):
                a_text = actor_el.get_text(strip=True)
                if a_text and a_text not in seen_actors:
                    seen_actors.add(a_text)
                    actors.append(a_text)

    if not tags:
        seen_tags_fb: set[str] = set()
        for tag_el in soup.select(".panel-block .value a[href*='/tags']"):
            t_text = tag_el.get_text(strip=True)
            if t_text and t_text not in seen_tags_fb:
                seen_tags_fb.add(t_text)
                tags.append(t_text)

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
        "code": code,
        "releaseDate": release_date,
        "duration": duration,
        "studio": studio,
        "rating": rating,
        "ratingScore": rating_score,
        "actors": actors,
        "detailUrl": detail_url,
        "detailHtml": "",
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

    list_path = str(cfg.get("listPath") or "/tags/uncensored?c10=1").strip()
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

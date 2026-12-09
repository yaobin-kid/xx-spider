"""JavBus scraper plugin: uncensored list pages, detail metadata and AJAX magnets."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

SIZE_RE = re.compile(r"([\d.]+)\s*(TB|GB|MB|KB|B)\b", re.IGNORECASE)
GID_RE = re.compile(r"gid\s*=\s*['\"]?(\d+)")
UC_RE = re.compile(r"uc\s*=\s*['\"]?(\d+)")
IMG_RE = re.compile(r"img\s*=\s*['\"]([^'\"]*)['\"]")
LANG_RE = re.compile(r"lang\s*=\s*['\"]([^'\"]*)['\"]")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _base_headers(user_agent: str) -> dict[str, str]:
    """Full browser-like headers; JavBus redirects bare HTTP clients to driver-verify."""
    return {
        "User-Agent": user_agent or DEFAULT_UA,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,image/apng,*/*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
        "sec-ch-ua": '"Chromium";v="131", "Google Chrome";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    }


def _ajax_headers(base: dict[str, str], detail_url: str) -> dict[str, str]:
    return {
        **base,
        "Referer": detail_url,
        "X-Requested-With": "XMLHttpRequest",
        "Accept": "text/html, */*; q=0.01",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }


def _parse_size_bytes(text: str) -> int:
    m = SIZE_RE.search(text or "")
    if not m:
        return 0
    value = float(m.group(1))
    unit = m.group(2).upper()
    factor = {"TB": 1024**4, "GB": 1024**3, "MB": 1024**2, "KB": 1024, "B": 1}[unit]
    return int(value * factor)


def _label_value(paragraph: Any) -> str:
    text = paragraph.get_text(" ", strip=True)
    return re.sub(r"^[^:：]*[:：]\s*", "", text).strip()


def _build_cookies(plugin_cfg: dict[str, Any], context: dict[str, Any]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    raw_cookie = str(plugin_cfg.get("cookie") or os.environ.get("AVSPIDER_JAVBUS_COOKIE", "")).strip()
    if raw_cookie:
        for part in raw_cookie.split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                if key.strip():
                    cookies[key.strip()] = value.strip()
    cf_cookies = (context.get("cfBypass") or {}).get("cookies") or {}
    if isinstance(cf_cookies, dict):
        cookies.update({str(k): str(v) for k, v in cf_cookies.items()})
    return cookies


def _resolve_proxy(context: dict[str, Any]) -> str:
    return str(context.get("proxyUrl") or os.environ.get("AVSPIDER_PROXY_URL", "")).strip()


async def _get(client: httpx.AsyncClient, url: str, headers: dict[str, str], retries: int = 2) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(max(retries, 1) + 1):
        try:
            resp = await client.get(url, headers=headers)
            if resp.status_code in (429, 500, 502, 503, 504):
                last_exc = RuntimeError(f"JavBus 请求失败 ({url}): HTTP {resp.status_code}")
                if attempt < retries:
                    await asyncio.sleep(min(2.0 * (attempt + 1), 8.0))
                continue
            if "driver-verify" in str(resp.url):
                await _pass_age_verify(client, headers, str(resp.url))
                resp = await client.get(url, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"JavBus 请求失败 ({url}): HTTP {resp.status_code}")
            return resp
        except Exception as exc:
            last_exc = exc
    raise RuntimeError(str(last_exc) if last_exc else "JavBus 请求失败")


async def _pass_age_verify(client: httpx.AsyncClient, headers: dict[str, str], verify_url: str) -> None:
    """Complete JavBus age dialog by POSTing the confirmation form."""
    try:
        await client.get(verify_url, headers=headers)
        await client.post(
            verify_url,
            headers={**headers, "Content-Type": "application/x-www-form-urlencoded", "Referer": verify_url},
            content="Submit=%E7%A2%BA%E8%AA%8D",
        )
    except Exception as exc:
        logger.warning("JavBus 年龄验证失败: %s", exc)


def _parse_list(html: str, page_url: str, max_items: int) -> tuple[list[dict[str, Any]], bool]:
    soup = BeautifulSoup(html, "lxml")
    items: list[dict[str, Any]] = []
    for node in soup.select("div.item"):
        if max_items and len(items) >= max_items:
            break
        link = node.select_one("a.movie-box")
        if not link or not link.get("href"):
            continue
        detail_url = urljoin(page_url, str(link["href"]).strip())
        ext_id = urlparse(detail_url).path.rstrip("/").split("/")[-1]
        img = node.select_one(".photo-frame img")
        cover_url = urljoin(page_url, str(img.get("src") or "").strip()) if img else ""
        title = str(img.get("title") or "").strip() if img else ""
        code = ext_id
        release_date = ""
        info = node.select_one(".photo-info span")
        if info:
            name_parts: list[str] = []
            for child in info.children:
                if getattr(child, "name", None) in ("br", "div"):
                    break
                text = child.get_text(" ", strip=True) if hasattr(child, "get_text") else str(child)
                if text.strip():
                    name_parts.append(text.strip())
            name = " ".join(name_parts).strip()
            if name:
                title = name
            dates = [d.get_text(" ", strip=True) for d in info.select("date")]
            if dates:
                code = dates[0] or ext_id
            if len(dates) > 1:
                release_date = dates[1]
        items.append(
            {
                "externalId": ext_id,
                "title": title or code,
                "code": code,
                "releaseDate": release_date,
                "detailUrl": detail_url,
                "coverUrl": cover_url,
                "coverReferer": detail_url,
                "tags": [],
                "magnets": [],
            }
        )
    return items, soup.select_one("a#next") is not None


def _parse_detail(html: str, detail_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    info = soup.select_one(".col-md-3.info")
    code = release_date = duration = studio = ""
    if info:
        for paragraph in info.find_all("p"):
            header = paragraph.select_one("span.header")
            if not header:
                continue
            label = header.get_text(" ", strip=True).rstrip(":：")
            if label == "識別碼":
                code = _label_value(paragraph)
            elif label == "發行日期":
                release_date = _label_value(paragraph)
            elif label == "長度":
                duration = _label_value(paragraph)
            elif label == "製作商":
                studio = _label_value(paragraph)

    actors: list[str] = []
    if info:
        for node in info.select(".star-name a"):
            name = str(node.get("title") or node.get_text(" ", strip=True)).strip()
            if name and name not in actors:
                actors.append(name)
        if not actors:
            for node in info.select("a[href*='/star/']"):
                name = str(node.get("title") or node.get_text(" ", strip=True)).strip()
                if name and name not in actors:
                    actors.append(name)

    tags: list[str] = []
    if info:
        for node in info.select(".genre a[href*='/genre/']"):
            tag = node.get_text(" ", strip=True)
            if tag and tag not in tags:
                tags.append(tag)

    h3 = soup.select_one("h3")
    title = h3.get_text(" ", strip=True) if h3 else ""
    if code and title.startswith(code):
        title = title[len(code) :].strip()

    cover_el = soup.select_one(".bigImage img") or soup.select_one("img[src*='/imgs/cover/']")
    cover_url = urljoin(detail_url, str(cover_el.get("src") or "").strip()) if cover_el else ""

    gallery: list[str] = []
    for node in soup.select("#sample-waterfall a.sample-box, a.sample-box"):
        href = str(node.get("href") or "").strip()
        img = node.select_one("img")
        candidates = [href]
        if img is not None:
            candidates.extend(
                [
                    str(img.get("data-src") or "").strip(),
                    str(img.get("data-original") or "").strip(),
                    str(img.get("src") or "").strip(),
                ]
            )
        href = next(
            (
                c
                for c in candidates
                if c and re.search(r"\.(?:jpe?g|png|webp|gif|avif)(?:\?|$)", c, re.IGNORECASE)
            ),
            "",
        )
        if not href:
            continue
        image_url = urljoin(detail_url, href)
        if image_url not in gallery:
            gallery.append(image_url)

    gid_match = GID_RE.search(html)
    uc_match = UC_RE.search(html)
    img_match = IMG_RE.search(html)
    lang_match = LANG_RE.search(html)
    gid = gid_match.group(1) if gid_match else ""
    uc = uc_match.group(1) if uc_match else "1"
    cover_path = img_match.group(1) if img_match else ""
    lang = lang_match.group(1) if lang_match else "zh"

    return {
        "title": title or code,
        "code": code,
        "releaseDate": release_date,
        "duration": duration,
        "studio": studio,
        "actors": actors,
        "tags": tags,
        "coverUrl": cover_url,
        "galleryUrls": gallery[:24],
        "gid": gid,
        "uc": uc,
        "coverPath": cover_path,
        "lang": lang,
    }


def _parse_magnets(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "lxml")
    magnets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in soup.select("tr"):
        link = row.select_one("a[href^='magnet:']")
        if not link:
            continue
        uri = str(link.get("href") or "").strip()
        if not uri or uri in seen:
            continue
        cells = row.find_all("td")
        name = link.get_text(" ", strip=True).strip()
        if not name and cells:
            name = cells[0].get_text(" ", strip=True)
        name = re.sub(r"\s*(高清|字幕|本週新種)\s*$", "", name).strip()
        size_text = cells[1].get_text(" ", strip=True) if len(cells) > 1 else ""
        seen.add(uri)
        magnets.append(
            {
                "uri": uri,
                "name": name,
                "sizeText": size_text,
                "sizeBytes": _parse_size_bytes(size_text),
            }
        )
    return magnets


def _site_base(plugin_cfg: dict[str, Any], detail_url: str = "") -> str:
    if detail_url:
        parsed = urlparse(detail_url)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return str(plugin_cfg.get("baseUrl") or "https://www.javbus.com").rstrip("/")


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "list")
    page = max(int(payload.get("page") or 1), 1)
    keyword = str(payload.get("keyword") or "").strip()
    external_id = str(payload.get("externalId") or "").strip()
    context = payload.get("context") or {}
    cfg = payload.get("pluginConfig") or {}

    base = _site_base(cfg).rstrip("/")
    list_path = str(cfg.get("listPath") or "/uncensored").rstrip("/") or "/uncensored"
    max_items = int(cfg.get("maxItems") or 30)
    timeout_sec = float(cfg.get("timeoutSec") or 25)
    user_agent = str((context.get("cfBypass") or {}).get("userAgent") or cfg.get("userAgent") or DEFAULT_UA)
    headers = _base_headers(user_agent)
    cookies = _build_cookies(cfg, context)
    proxy = _resolve_proxy(context) or None

    client_kwargs: dict[str, Any] = {
        "timeout": timeout_sec,
        "follow_redirects": True,
        "headers": headers,
    }
    if proxy:
        client_kwargs["proxy"] = proxy
    if cookies:
        client_kwargs["cookies"] = cookies

    async with httpx.AsyncClient(**client_kwargs) as client:
        if action == "detail":
            if not external_id:
                return {"sourceId": "javbus", "page": 1, "hasMore": False, "items": []}
            detail_url = external_id if external_id.startswith("http") else f"{base}/{external_id.lstrip('/')}"
            resp = await _get(client, detail_url, headers)
            parsed = _parse_detail(resp.text, detail_url)
            magnets: list[dict[str, Any]] = []
            if parsed.get("gid"):
                site = _site_base(cfg, detail_url)
                ajax_url = (
                    f"{site}/ajax/uncledatoolsbyajax.php"
                    f"?gid={parsed['gid']}&lang={parsed['lang']}"
                    f"&img={quote(str(parsed['coverPath']), safe='/:')}"
                    f"&uc={parsed['uc']}&floor={random.randint(1, 1000)}"
                )
                ajax_resp = await _get(client, ajax_url, _ajax_headers(headers, detail_url))
                magnets = _parse_magnets(ajax_resp.text)
            item = {
                "externalId": external_id.rstrip("/").split("/")[-1],
                "title": parsed["title"],
                "code": parsed["code"],
                "releaseDate": parsed["releaseDate"],
                "duration": parsed["duration"],
                "studio": parsed["studio"],
                "actors": parsed["actors"],
                "detailUrl": detail_url,
                "coverUrl": parsed["coverUrl"],
                "coverReferer": detail_url,
                "galleryUrls": parsed.get("galleryUrls") or [],
                "tags": parsed["tags"],
                "magnets": magnets,
            }
            return {"sourceId": "javbus", "page": 1, "hasMore": False, "items": [item]}

        if keyword:
            page_url = f"{base}/search/{quote(keyword)}"
            if page > 1:
                page_url += f"/{page}"
            has_more = False
            max_items = min(max_items, 30)
        else:
            page_url = f"{base}{list_path}" if page == 1 else f"{base}{list_path}/page/{page}"
        resp = await _get(client, page_url, headers)
        items, detected_more = _parse_list(resp.text, page_url, max_items)
        if keyword:
            detected_more = False
        return {"sourceId": "javbus", "page": page, "hasMore": detected_more, "items": items}

"""User-configurable scraper engine: CSS rules, API magnets, pacing and CRUD.

The engine is driven by :class:`~server.app.models.CustomSourceDefinition` so a
new source can be created from the web UI step by step without writing code.
It supports:

* list pages built from URL templates (``{page}`` / ``{keyword}``),
* CSS extraction rules for list and detail fields,
* magnet collection from HTML, AJAX HTML fragments or JSON APIs,
* request template variables harvested from detail HTML / list item fields,
* per-source proxy, FlareSolverr, cookie and User-Agent configuration,
* human-like pacing with jitter, per-minute throttling and retry backoff.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import random
import re
import time
import uuid
from collections import deque
from datetime import datetime
from html import unescape as html_unescape
from typing import Any
from urllib.parse import urljoin, urlparse, urlsplit

import httpx
from bs4 import BeautifulSoup

from ..db import Database, utc_now_iso
from ..models import (
    CustomLintItem,
    CustomNetworkConfig,
    CustomSourceDefinition,
    CustomSourcePayload,
    CustomSourceUpdatePayload,
    FieldRule,
    GalleryConfig,
    MagnetConfig,
    MagnetRule,
    TextReplaceRule,
)
from .browser_renderer import playwright_available, render_with_playwright
from .network_service import NetworkService
from .site_cookie_service import SiteCookieService

logger = logging.getLogger(__name__)

_BASE64_ATOB_RE = re.compile(r"atob\(\s*['\"]([A-Za-z0-9+/=\s]+)['\"]\s*\)")

# 剧照兜底：站点常把图片数组写进 <script>（点击按钮时才渲染成 DOM），这里直接正则捞出来。
# 允许相对路径（如 "/p/1.jpg"），统一在 normalize 阶段补成绝对地址。
_GALLERY_SCRIPT_RE = (
    r"""["']([^"'\s<>]{2,}?\.(?:jpe?g|png|webp|gif|avif)(?:\?[^"'\s]*)?)["']"""
)

# 未填剧照选择器时的默认取值范围（缩略图瀑布流 / 样本图容器）
_GALLERY_DEFAULT_SELECTOR = (
    "#sample-waterfall a, div.sample-box a, .sample-box a, .gallery a, .thumbnails a"
)

_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|gif|avif)(?:\?|$)", re.IGNORECASE)


def _inline_decoded_html(text: str) -> str:
    """展开 ``<script>...atob('base64')...</script>`` 里编码的 HTML。

    部分站点不直接返回内容，而是把 HTML base64 后由 JS 写回页面
    （``decodeURIComponent(escape(atob("...")))`` + ``innerHTML``）。
    这里直接把解码结果拼回响应文本，CSS 规则即可正常匹配，无需浏览器渲染。
    """
    if "atob(" not in text:
        return text

    extras: list[str] = []
    for match in _BASE64_ATOB_RE.finditer(text):
        raw = re.sub(r"\s+", "", match.group(1))
        try:
            decoded = base64.b64decode(raw, validate=False).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            continue
        if re.search(r"<[a-zA-Z][^>]*>", decoded):
            extras.append(decoded)

    if not extras:
        return text
    # 放在最前面，向导里“抓取 HTML”预览能直接看到真实结构
    return "\n".join(extras) + "\n" + text

SIZE_RE = re.compile(r"([\d.]+)\s*(TB|GB|MB|KB|B)\b", re.IGNORECASE)
CF_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "checking your browser before accessing",
    "_cf_chl_opt",
    "attention required! | cloudflare",
)
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "same-origin",
    "Upgrade-Insecure-Requests": "1",
}
URL_ATTRS = {"href", "src", "srcset", "data-src", "data-original", "poster", "action"}

# 用户规则里允许直接使用的标准字段，其余键会原样保留在 item 中
FIELD_ALIASES = {
    "external_id": "externalId",
    "detail_url": "detailUrl",
    "cover_url": "coverUrl",
    "cover_referer": "coverReferer",
    "gallery_urls": "galleryUrls",
    "gallery": "galleryUrls",
    "samples": "galleryUrls",
    "release_date": "releaseDate",
    "rating_score": "ratingScore",
}

LIST_REQUIRED_FIELDS = ("detailUrl", "title")

# URL 里的页码查询参数（?page=1 / &p=2），模板没写 {page} 时按它替换页码
PAGE_QUERY_RE = re.compile(r"([?&](?:page|p)=)(\d+)", re.IGNORECASE)


def apply_page_to_url(url: str, page: int) -> str:
    """把页码写进列表地址。

    优先替换模板里的 ``{page}`` 占位符；没有占位符时，退化为替换 URL 上已有的
    ``?page=1`` / ``&page=2`` 参数值，这样用户直接填第一页地址也能正确翻页。
    """
    if "{page}" in url:
        return url.replace("{page}", str(page))
    if PAGE_QUERY_RE.search(url):
        return PAGE_QUERY_RE.sub(lambda m: f"{m.group(1)}{page}", url, count=1)
    return url


def parse_size_bytes(text: str) -> int:
    """Convert human readable size text (e.g. ``4.08GB``) into bytes."""
    match = SIZE_RE.search(text or "")
    if not match:
        return 0
    value = float(match.group(1))
    unit = match.group(2).upper()
    factor = {"TB": 1024**4, "GB": 1024**3, "MB": 1024**2, "KB": 1024, "B": 1}[unit]
    return int(value * factor)


def get_json_path(data: Any, path: str) -> Any:
    """Read a dotted path (with list indexes) from decoded JSON."""
    if not path:
        return data
    cur = data
    for part in path.split("."):
        if part == "":
            continue
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if cur is None:
            return None
    return cur


def _as_rule(rule: Any) -> FieldRule:
    if isinstance(rule, FieldRule):
        return rule
    if isinstance(rule, dict):
        return FieldRule.model_validate(rule)
    if isinstance(rule, str):
        return FieldRule(selector=rule)
    return FieldRule()


def _b64_decode_text(value: str) -> str:
    """把 base64 编码的文本解码成原文；解码失败时原样返回。"""
    raw = re.sub(r"\s+", "", value or "")
    if not raw:
        return value
    try:
        decoded = base64.b64decode(raw + "=" * (-len(raw) % 4), validate=False)
        return html_unescape(decoded.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 - 非法 base64 时保留原值
        return value


def _format_magnet(value: Any, *, regex: str = "", decode: str = "") -> str:
    """按磁力规则做 正则截取 → base64 解码 → HTML 反转义。"""
    text = str(value or "").strip()
    if regex:
        text = _apply_regex(text, regex, 1)
    if decode == "base64":
        text = _b64_decode_text(text)
    return html_unescape(text).strip()


def _apply_regex(value: str, pattern: str, group: int) -> str:
    if not pattern:
        return value
    try:
        match = re.search(pattern, value, re.IGNORECASE | re.DOTALL)
    except re.error:
        return value
    if not match:
        return ""
    try:
        if match.lastindex and group <= match.lastindex:
            return match.group(group)
        return match.group(0)
    except IndexError:
        return match.group(0)


def _pick_largest_srcset(value: str) -> str:
    """Pick the highest-resolution URL from a srcset attribute."""
    best_url = ""
    best_score = -1.0
    for part in str(value or "").split(","):
        bits = part.strip().split()
        if not bits:
            continue
        url = bits[0]
        score = 0.0
        if len(bits) > 1:
            desc = bits[1].lower().strip()
            try:
                if desc.endswith("w"):
                    score = float(desc[:-1])
                elif desc.endswith("x"):
                    score = float(desc[:-1]) * 1000.0
            except ValueError:
                score = 0.0
        if url and score > best_score:
            best_url, best_score = url, score
    return best_url


def _best_image_src(el: Any) -> str:
    """Return the highest-quality image URL available on an element.

    Many gallery pages lazy-load a tiny placeholder in ``src`` while the real
    image lives in ``data-src``/``data-original`` or a wide ``srcset`` entry.
    Using those avoids saving blurry thumbnails.
    """
    src = str(el.get("src") or "").strip()
    # Lazy-loaded images often keep a tiny placeholder in src; the real URL is
    # in a data-* attribute, so prefer those when present.
    for key in ("data-original", "data-src", "data-lazy-src", "data-echo", "data-url"):
        candidate = str(el.get(key) or "").strip()
        if candidate and not candidate.startswith("data:") and candidate != src:
            return candidate
    for key in ("srcset", "data-srcset"):
        best = _pick_largest_srcset(str(el.get(key) or ""))
        if best:
            return best
    return src


def extract_value(
    node: Any,
    rule: Any,
    base_url: str,
    *,
    default_attr: str = "text",
) -> Any:
    """Extract one value (or a list when ``multiple``) using a field rule."""
    r = _as_rule(rule)
    attr = r.attr or default_attr
    selector = r.selector.strip()
    try:
        elements = node.select(selector) if selector else [node]
    except Exception:
        elements = [node]

    def one(el: Any) -> str:
        if attr == "text":
            raw = el.get_text(" ", strip=True)
        elif attr == "html":
            raw = el.decode_contents() if hasattr(el, "decode_contents") else str(el)
        elif attr == "srcset":
            raw = _pick_largest_srcset(str(el.get("srcset") or el.get("data-srcset") or ""))
        elif attr == "src":
            raw = _best_image_src(el)
        else:
            raw = el.get(attr) or ""
        raw = str(raw).strip()
        raw = _apply_regex(raw, r.regex, r.group)
        if getattr(r, "decode", "") == "base64":
            raw = _b64_decode_text(raw)
        if r.url is True or (r.url is None and attr in URL_ATTRS):
            if raw:
                raw = urljoin(base_url, raw)
        return raw.strip()

    if r.multiple:
        values: list[str] = []
        for el in elements:
            value = one(el)
            if value and value not in values:
                values.append(value)
        return values

    if not elements:
        return [] if r.multiple else (r.default or "")
    value = one(elements[0])
    return value if value else (r.default or "")


def _to_text(value: Any) -> str:
    if isinstance(value, list):
        return value[0] if value else ""
    return str(value or "").strip()


def _to_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    text = str(value or "").strip()
    return [text] if text else []


def normalize_movie_item(raw: dict[str, Any], *, detail_url: str = "", list_url: str = "") -> dict[str, Any]:
    """Map user-defined field keys onto the standard movie item contract."""
    mapped: dict[str, Any] = {}
    for key, value in raw.items():
        mapped[FIELD_ALIASES.get(key, key)] = value

    final_detail_url = _to_text(mapped.get("detailUrl")) or detail_url
    title = _to_text(mapped.get("title"))
    code = _to_text(mapped.get("code"))
    external_id = _to_text(mapped.get("externalId"))
    if not external_id:
        path = urlparse(final_detail_url).path.rstrip("/")
        external_id = path.split("/")[-1] if path else ""
    if not external_id:
        basis = final_detail_url or title or code
        external_id = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16] if basis else uuid.uuid4().hex[:16]
    if not title:
        title = code or external_id

    actors = _to_list(mapped.get("actors"))
    tags = _to_list(mapped.get("tags"))
    rating_score = mapped.get("ratingScore") or 0.0
    try:
        rating_score = float(rating_score)
    except (TypeError, ValueError):
        rating_score = 0.0

    magnets_raw = mapped.get("magnets")
    magnets: list[dict[str, Any]] = []
    if isinstance(magnets_raw, list):
        for mag in magnets_raw:
            if not isinstance(mag, dict):
                continue
            uri = str(mag.get("uri") or "").strip()
            if not uri.startswith("magnet:"):
                continue
            magnets.append(
                {
                    "uri": uri,
                    "name": str(mag.get("name") or "").strip(),
                    "sizeText": str(mag.get("sizeText") or "").strip(),
                    "sizeBytes": int(mag.get("sizeBytes") or 0),
                }
            )

    return {
        "externalId": external_id,
        "title": title,
        "code": code,
        "releaseDate": _to_text(mapped.get("releaseDate")),
        "duration": _to_text(mapped.get("duration")),
        "studio": _to_text(mapped.get("studio")),
        "rating": _to_text(mapped.get("rating")),
        "ratingScore": rating_score,
        "actors": actors,
        "tags": tags,
        "detailUrl": final_detail_url,
        "coverUrl": _to_text(mapped.get("coverUrl")),
        "galleryUrls": _to_list(mapped.get("galleryUrls")),
        "coverReferer": _to_text(mapped.get("coverReferer")) or final_detail_url or list_url,
        "detailHtml": str(mapped.get("detailHtml") or ""),
        "magnets": magnets,
    }


class _Throttle:
    """Per-site pacing state used to mimic human browsing.

    按站点（而不是采集源）保存节流状态：同一个站点配了多条采集规则时，
    它们必须共享同一份间隔与每分钟请求数配额，否则串行执行也会超频触发风控。
    """

    def __init__(self) -> None:
        self.last_at: float = 0.0
        self.recent: deque[float] = deque()


def site_group_key(url: str) -> str:
    """把采集地址归一成站点分组键：去掉协议头、路径与末尾 ``/``，只保留小写主机名。

    ``http://www.test.com``、``https://www.test.com/``、
    ``https://www.test.com/list?page=1`` 都会归到 ``www.test.com``。
    解析不出主机名时返回空串，由调用方退化为按采集源 ID 处理。
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"//{raw}"
    try:
        host = (urlsplit(raw).hostname or "").strip(".")
    except ValueError:
        host = ""
    if not host:
        # urlsplit 解析失败时退化为手工截断：去掉协议头，取第一个 / 之前的部分
        host = raw.split("://")[-1].split("/")[0].split("?")[0].split("#")[0].split("@")[-1]
        host = host.split(":")[0].strip(".")
    return host.lower()


class CustomScraperService:
    """CRUD plus execution for user-defined web scrapers."""

    def __init__(
        self,
        db: Database,
        network: NetworkService,
        cookie_manager: SiteCookieService | None = None,
    ) -> None:
        self.db = db
        self.network = network
        self.cookie_manager = cookie_manager
        self._throttles: dict[str, _Throttle] = {}

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _row_to_source(self, row: Any) -> dict[str, Any]:
        try:
            definition = json.loads(row["definition_json"] or "{}")
        except json.JSONDecodeError:
            definition = {}
        return {
            "id": row["id"],
            "name": row["name"],
            "enabled": bool(row["enabled"]),
            "definition": definition,
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_sources(self) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute("SELECT * FROM custom_sources ORDER BY created_at DESC").fetchall()
        items = [self._row_to_source(r) for r in rows]
        last_logs = self._last_scrape_map()
        for item in items:
            item["lastScrape"] = last_logs.get(item["id"])
        return items

    def _last_scrape_map(self) -> dict[str, dict[str, Any]]:
        """每个采集源最近一次采集的统计，直接挂在采集源列表上，不用点开日志。"""
        try:
            with self.db.session() as conn:
                rows = conn.execute(
                    """
                    SELECT l.* FROM custom_scrape_logs l
                    JOIN (
                        SELECT source_id, MAX(id) AS max_id
                        FROM custom_scrape_logs
                        GROUP BY source_id
                    ) t ON l.id = t.max_id
                    """
                ).fetchall()
        except Exception as exc:  # noqa: BLE001 - 统计失败不影响采集源列表
            logger.warning("读取最近采集统计失败: %s", exc)
            return {}
        return {
            r["source_id"]: {
                "id": int(r["id"]),
                "startedAt": r["started_at"],
                "finishedAt": r["finished_at"],
                "status": r["status"],
                "listItemCount": int(r["list_item_count"] or 0),
                "savedCount": int(r["saved_count"] or 0),
                "skippedCount": int(r["skipped_count"] or 0),
                "tombstoneSkipped": int(r["tombstone_skipped"] or 0),
                "noMagnetSkipped": int(r["no_magnet_skipped"] or 0),
                "detailFailedCount": int(r["detail_failed_count"] or 0),
                "message": r["message"] or "",
            }
            for r in rows
        }

    def list_source_summaries(self) -> list[dict[str, str]]:
        """Enabled custom sources in the /api/sources response shape."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, name FROM custom_sources WHERE enabled = 1 ORDER BY created_at DESC"
            ).fetchall()
        return [{"id": r["id"], "name": r["name"]} for r in rows]

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self.db.session() as conn:
            row = conn.execute("SELECT * FROM custom_sources WHERE id = ?", (source_id,)).fetchone()
        return self._row_to_source(row) if row else None

    def create_source(self, payload: CustomSourcePayload) -> dict[str, Any]:
        source_id = f"custom_{uuid.uuid4().hex[:10]}"
        now = utc_now_iso()
        definition = payload.definition.model_dump()
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO custom_sources (id, name, enabled, definition_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    payload.name.strip(),
                    1 if payload.enabled else 0,
                    json.dumps(definition, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        return self.get_source(source_id) or {}

    def update_source(self, source_id: str, payload: CustomSourceUpdatePayload) -> dict[str, Any] | None:
        existing = self.get_source(source_id)
        if not existing:
            return None
        name = payload.name.strip() if payload.name else existing["name"]
        enabled = existing["enabled"] if payload.enabled is None else bool(payload.enabled)
        definition = (
            payload.definition.model_dump() if payload.definition is not None else existing["definition"]
        )
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE custom_sources
                SET name = ?, enabled = ?, definition_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name,
                    1 if enabled else 0,
                    json.dumps(definition, ensure_ascii=False),
                    utc_now_iso(),
                    source_id,
                ),
            )
        return self.get_source(source_id)

    def delete_source(self, source_id: str) -> bool:
        with self.db.session() as conn:
            cursor = conn.execute("DELETE FROM custom_sources WHERE id = ?", (source_id,))
            # 采集源都不存在了，墓碑也一并清掉，避免残留记录无限堆积
            conn.execute("DELETE FROM deleted_movies WHERE source_id = ?", (source_id,))
        return cursor.rowcount > 0

    def ensure_definition(self, source_id: str) -> CustomSourceDefinition:
        source = self.get_source(source_id)
        if not source:
            raise ValueError(f"未找到自定义采集源: {source_id}")
        if not source["enabled"]:
            raise ValueError(f"自定义采集源已禁用: {source_id}")
        return CustomSourceDefinition.model_validate(source["definition"])

    # ------------------------------------------------------------------
    # Networking
    # ------------------------------------------------------------------
    def _parse_cookie(self, raw: str) -> dict[str, str]:
        cookies: dict[str, str] = {}
        for part in (raw or "").split(";"):
            if "=" in part:
                key, value = part.split("=", 1)
                if key.strip():
                    cookies[key.strip()] = value.strip()
        return cookies

    def _build_headers(self, definition: CustomSourceDefinition, referer: str = "") -> dict[str, str]:
        net = definition.network
        headers = dict(BROWSER_HEADERS)
        headers["User-Agent"] = net.userAgent.strip() or DEFAULT_UA
        headers.update({str(k): str(v) for k, v in (net.headers or {}).items()})
        if referer:
            headers["Referer"] = referer
        return headers

    async def _wait_turn(self, throttle_key: str, definition: CustomSourceDefinition, delay_ms: int | None = None) -> None:
        behavior = definition.behavior
        throttle = self._throttles.setdefault(throttle_key, _Throttle())
        low = max(0, int(behavior.minDelayMs))
        high = max(low, int(behavior.maxDelayMs))
        gap = (random.randint(low, high) if high > low else low) / 1000.0
        if delay_ms is not None:
            gap = max(0, int(delay_ms)) / 1000.0
        now = time.monotonic()
        if throttle.last_at:
            remaining = throttle.last_at + gap - now
            if remaining > 0:
                await asyncio.sleep(remaining)
        rpm = max(1, int(behavior.requestsPerMinute))
        now = time.monotonic()
        window = throttle.recent
        while window and now - window[0] > 60.0:
            window.popleft()
        if len(window) >= rpm:
            wait = 60.0 - (now - window[0]) + random.uniform(0.2, 1.0)
            if wait > 0:
                await asyncio.sleep(wait)
            now = time.monotonic()
            while window and now - window[0] > 60.0:
                window.popleft()
        window.append(now)
        throttle.last_at = now

    def _render_engine_order(self, net: CustomNetworkConfig, solver_url: str) -> list[str]:
        """按配置给出渲染引擎的尝试顺序，auto 模式在两种引擎间自动回退。"""
        engine = (getattr(net, "renderEngine", "") or "auto").strip().lower()
        if engine == "playwright":
            return ["playwright"]
        if engine == "flaresolverr":
            return ["flaresolverr"]
        allow_solver = bool(net.useFlareSolverr and solver_url)
        order = ["playwright", "flaresolverr"] if playwright_available() else ["flaresolverr", "playwright"]
        if not allow_solver:
            order = [name for name in order if name != "flaresolverr"]
        return order

    async def _render_page(
        self,
        url: str,
        *,
        net: CustomNetworkConfig,
        solver_url: str,
        proxy_url: str,
        timeout_ms: int,
        cookies: dict[str, str] | None = None,
        click_steps: list[dict[str, Any]] | None = None,
        page_script: str = "",
        click_report_out: dict[str, Any] | None = None,
    ) -> tuple[str, dict[str, str], str, str]:
        """调用可用的渲染引擎打开页面，返回 (HTML, cookies, UA, 引擎名)。"""
        errors: list[str] = []
        engines = self._render_engine_order(net, solver_url)
        steps = [s for s in (click_steps or []) if str(s.get("selector") or "").strip()]
        script = (page_script or "").strip()
        if steps or script:
            # 点击动作和 JS 预处理只有 Playwright 支持，FlareSolverr 点不了按钮也跑不了脚本
            if "playwright" not in engines:
                raise RuntimeError(
                    "「渲染后自动点击 / JS 预处理」需要 Playwright：请先安装 "
                    "pip install playwright && playwright install chromium"
                )
            engines = ["playwright"]
        for name in engines:
            try:
                if name == "playwright":
                    render_kwargs: dict[str, Any] = {
                        "proxy_url": proxy_url,
                        "timeout_ms": timeout_ms,
                        "cookies": cookies,
                    }
                    if net.userAgent:
                        render_kwargs["user_agent"] = net.userAgent
                    if steps:
                        render_kwargs["click_steps"] = steps
                    if script:
                        render_kwargs["page_script"] = script
                    page = await render_with_playwright(url, **render_kwargs)
                    if click_report_out is not None and page.click_failed:
                        click_report_out["clickFailed"] = page.click_failed
                    if not page.html.strip():
                        raise RuntimeError("返回了空页面")
                    # 把渲染拿到的会话持久化，后续直接请求可复用，减少挑战次数
                    try:
                        self.network.persist_cf_session(page.cookies, page.user_agent)
                    except Exception:  # noqa: BLE001 - 持久化失败不影响本次采集
                        logger.debug("持久化 CF 会话失败", exc_info=True)
                    logger.info("Playwright 渲染成功: %s", url)
                    return page.html, page.cookies, page.user_agent, name
                if not solver_url:
                    raise RuntimeError("未配置求解地址（设置 → 网络）")
                html, cookies, ua = await self.network.solve_with_flaresolverr(
                    url,
                    solver_url=solver_url,
                    proxy_url=proxy_url,
                    timeout_ms=timeout_ms,
                    cookies=cookies,
                )
                if not html.strip():
                    raise RuntimeError("返回了空页面")
                logger.info("FlareSolverr 渲染成功: %s", url)
                return html, cookies, ua, name
            except Exception as exc:  # noqa: BLE001 - 逐个引擎尝试并汇总错误
                errors.append(f"{name}: {exc}")
        if not errors:
            raise RuntimeError(
                "没有可用的渲染引擎：请在 设置 → 网络 配置 FlareSolverr，"
                "或安装 Playwright（pip install playwright && playwright install chromium）"
            )
        raise RuntimeError("；".join(errors))

    async def _fetch_text(
        self,
        url: str,
        *,
        source_key: str,
        definition: CustomSourceDefinition,
        referer: str = "",
        method: str = "GET",
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        delay_ms: int | None = None,
        with_meta: bool = False,
        meta_out: dict[str, Any] | None = None,
        click_steps: list[dict[str, Any]] | None = None,
        page_script: str = "",
    ) -> str | tuple[str, int, str, str]:
        net = definition.network
        headers = self._build_headers(definition, referer)
        if extra_headers:
            headers.update({str(k): str(v) for k, v in extra_headers.items()})
        # Cookie 管理器按请求域名自动匹配；规则内手填 Cookie 优先级更高。
        cookies = self.cookie_manager.cookies_for_url(url) if self.cookie_manager else {}
        cookies.update(self._parse_cookie(net.cookie))
        cf = (self.network.get_raw_settings().get("cfBypass") or {})
        cf_cookies = cf.get("cookies") or {}
        if isinstance(cf_cookies, dict):
            for key, value in cf_cookies.items():
                cookies.setdefault(str(key), str(value))

        proxy_url = ""
        if net.useProxy:
            proxy_url = self.network.resolve_proxy_for_source(source_key)
        solver_url = str(cf.get("solverUrl") or "").strip()
        timeout_sec = max(int(net.timeoutSec or 25), 5)
        attempts = max(1, int(net.retries or 1)) + 1

        last_exc: Exception | None = None
        # 节流按站点共享：同站点的多条采集规则必须共用同一份间隔与配额
        throttle_key = site_group_key(url) or source_key

        # 强制渲染：内容由 JS 动态生成时，直接请求只能拿到空壳，先交给渲染引擎。
        # 引擎按 net.renderEngine 选择，auto 模式会在 Playwright / FlareSolverr 之间自动回退。
        # 需要“渲染后点击”或“JS 预处理”时同样必须走渲染，否则拿不到改写后的 DOM。
        need_render = bool(click_steps) or bool((page_script or "").strip())
        if (net.forceRender or need_render) and method.upper() == "GET":
            try:
                # 渲染同样要占用配额，否则强制渲染的源会绕过全部节流
                await self._wait_turn(throttle_key, definition, delay_ms)
                solved_html, solved_cookies, solved_ua, engine = await self._render_page(
                    url,
                    net=net,
                    solver_url=solver_url,
                    proxy_url=proxy_url,
                    timeout_ms=max(timeout_sec * 1000, 30000),
                    cookies=cookies,
                    click_steps=click_steps,
                    page_script=page_script,
                    click_report_out=meta_out,
                )
            except Exception as exc:  # noqa: BLE001
                # 明确要求渲染时不再静默退回普通请求，否则拿到的仍是未渲染的空壳
                raise RuntimeError(f"浏览器渲染失败: {exc}") from exc
            if solved_html.strip():
                solved_html = _inline_decoded_html(solved_html)
                cookies.update(solved_cookies)
                if solved_ua:
                    headers["User-Agent"] = solved_ua
                if meta_out is not None:
                    meta_out["engine"] = engine
                if with_meta:
                    return solved_html, 200, "text/html; charset=utf-8", url
                return solved_html
            raise RuntimeError("浏览器渲染失败: 返回了空页面")

        for attempt in range(attempts):
            await self._wait_turn(throttle_key, definition, delay_ms)
            try:
                client_kwargs: dict[str, Any] = {
                    "timeout": timeout_sec,
                    "follow_redirects": True,
                    "headers": headers,
                    "cookies": cookies,
                }
                if proxy_url:
                    client_kwargs["proxy"] = proxy_url
                request: dict[str, Any] = {"headers": headers}
                content_type = str(headers.get("Content-Type") or "").lower()
                if method.upper() == "POST":
                    if "application/x-www-form-urlencoded" in content_type:
                        request["data"] = body or {}
                    else:
                        request["json"] = body or {}
                        headers.setdefault("Content-Type", "application/json")
                async with httpx.AsyncClient(**client_kwargs) as client:
                    resp = await client.request(method.upper(), url, **request)
                    # 兼容 JavBus 等站点的年龄确认跳转（driver-verify）
                    if "driver-verify" in str(resp.url):
                        verify_url = str(resp.url)
                        await client.get(verify_url, headers=headers)
                        await client.post(
                            verify_url,
                            headers={
                                **headers,
                                "Content-Type": "application/x-www-form-urlencoded",
                                "Referer": verify_url,
                            },
                            content="Submit=%E7%A2%BA%E8%AA%8D",
                        )
                        resp = await client.request(method.upper(), url, **request)
                    text = _inline_decoded_html(resp.text)
                    # 挑战页不一定返回 403/503：以 cf-mitigated 头和正文特征为准
                    cf_mitigated = (
                        str(resp.headers.get("cf-mitigated") or "").lower() == "challenge"
                    )
                    cf_challenge = cf_mitigated or any(
                        marker in text.lower() for marker in CF_MARKERS
                    )
                    if cf_challenge:
                        if net.useFlareSolverr and (solver_url or playwright_available()):
                            solved_html, solved_cookies, solved_ua, engine = await self._render_page(
                                url,
                                net=net,
                                solver_url=solver_url,
                                proxy_url=proxy_url,
                                timeout_ms=max(timeout_sec * 1000, 30000),
                                cookies=cookies,
                            )
                            cookies.update(solved_cookies)
                            if solved_ua:
                                headers["User-Agent"] = solved_ua
                            if meta_out is not None:
                                meta_out["engine"] = engine
                            solved_html = _inline_decoded_html(solved_html)
                            if with_meta:
                                return solved_html, 200, "text/html", url
                            return solved_html
                    if resp.status_code == 429:
                        retry_after = resp.headers.get("Retry-After", "")
                        try:
                            wait = float(retry_after)
                        except ValueError:
                            wait = 0.0
                        wait = max(wait, 2.0 * (attempt + 1) + random.uniform(0.5, 2.0))
                        last_exc = RuntimeError(f"请求被限流 (HTTP 429): {url}")
                        if attempt < attempts - 1:
                            await asyncio.sleep(min(wait, 30.0))
                            continue
                        raise last_exc
                    if resp.status_code in (500, 502, 503, 504):
                        last_exc = RuntimeError(f"站点暂时不可用 (HTTP {resp.status_code}): {url}")
                        if attempt < attempts - 1:
                            await asyncio.sleep(min(2.0 * (attempt + 1) + random.random(), 10.0))
                            continue
                        raise last_exc
                    resp.raise_for_status()
                    if with_meta:
                        return (
                            text,
                            resp.status_code,
                            str(resp.headers.get("content-type") or ""),
                            str(resp.url),
                        )
                    return text
            except Exception as exc:  # noqa: BLE001 - retried below
                last_exc = exc
                if attempt < attempts - 1:
                    await asyncio.sleep(min(1.5 * (attempt + 1) + random.random(), 8.0))
        raise RuntimeError(str(last_exc) if last_exc else f"抓取失败: {url}")

    # ------------------------------------------------------------------
    # URL building
    # ------------------------------------------------------------------
    def build_list_url(
        self, definition: CustomSourceDefinition, page: int, keyword: str = "", url_override: str = ""
    ) -> str:
        cfg = definition.list
        if url_override.strip():
            template = url_override.strip()
            return apply_page_to_url(template, page).replace("{keyword}", keyword)
        if keyword and getattr(cfg, "searchUrlTemplate", ""):
            template = cfg.searchUrlTemplate
            return (
                apply_page_to_url(template, page)
                .replace("{keyword}", keyword)
                .replace("{baseUrl}", definition.baseUrl)
            )
        if page <= 1 and cfg.firstPageUrl.strip():
            return cfg.firstPageUrl.strip()
        template = cfg.urlTemplate.strip() or definition.baseUrl.strip()
        if not template:
            return ""
        return (
            apply_page_to_url(template, page)
            .replace("{keyword}", keyword)
            .replace("{baseUrl}", definition.baseUrl)
        )

    def build_detail_url(
        self, definition: CustomSourceDefinition, external_id: str, detail_url: str = "", list_item: dict[str, Any] | None = None
    ) -> str:
        if detail_url.strip():
            return detail_url.strip()
        ext = external_id.strip()
        if ext.startswith("http://") or ext.startswith("https://"):
            return ext
        template = definition.detail.urlTemplate.strip()
        item = list_item or {}
        if template:
            return (
                template.replace("{externalId}", ext)
                .replace("{id}", ext)
                .replace("{code}", str(item.get("code") or ""))
                .replace("{baseUrl}", definition.baseUrl)
            )
        base = definition.baseUrl.strip()
        if not base:
            return ext
        return urljoin(base.rstrip("/") + "/", ext.lstrip("/"))

    # ------------------------------------------------------------------
    # 规则自检
    # ------------------------------------------------------------------
    def lint_definition(self, definition: CustomSourceDefinition) -> list[CustomLintItem]:
        """静态检查采集规则，返回可直接照着改的提示。

        这里只做“看配置就能发现”的问题：选择器为空、分页参数缺失、
        详情模板没有占位符、磁力规则一条都没有等。命中 0 条这类需要
        实际请求才能发现的问题由测试按钮覆盖。
        """
        issues: list[CustomLintItem] = []

        def add(level: str, field: str, message: str) -> None:
            issues.append(CustomLintItem(level=level, field=field, message=message))

        base_url = definition.baseUrl.strip()
        if not base_url:
            add("warning", "baseUrl", "基础地址为空：相对链接无法拼成完整 URL，建议填上站点域名。")

        cfg = definition.list
        if not cfg.itemSelector.strip():
            add("error", "list.itemSelector", "列表条目选择器为空：解析不到任何条目，请填写影片卡片的 CSS 选择器。")
        elif not cfg.fields:
            add("warning", "list.fields", "列表字段规则为空：至少需要标题和详情链接，否则条目没有任何有效信息。")
        else:
            if not any(
                rule.attr == "href" or rule.url for rule in cfg.fields.values()
            ):
                add(
                    "warning",
                    "list.fields.detailUrl",
                    "列表规则里没有取 href 的字段：详情页地址可能拼不出来，建议加一条取详情链接的规则。",
                )

        templates = [
            ("list.firstPageUrl", cfg.firstPageUrl.strip()),
            ("list.urlTemplate", cfg.urlTemplate.strip()),
            ("list.searchUrlTemplate", cfg.searchUrlTemplate.strip()),
        ]
        if not any(tpl for _, tpl in templates):
            add("error", "list.urlTemplate", "列表地址为空：至少填写第一页地址或带 {page} 的地址模板。")
        if cfg.maxPages > 1:
            has_page_placeholder = any("{page}" in tpl for _, tpl in templates if tpl)
            has_page_query = any(
                re.search(r"[?&](page|p)=\d*", tpl) for _, tpl in templates if tpl
            )
            if not has_page_placeholder and not has_page_query:
                add(
                    "warning",
                    "list.urlTemplate",
                    "最大页数大于 1，但地址里既没有 {page} 占位符也没有 page 参数："
                    "每页会抓到同一份内容，建议改成 https://站点/列表?page={page}。",
                )

        detail = definition.detail
        if not detail.enabled:
            add("warning", "detail.enabled", "详情页采集已关闭：只能用列表页字段入库，磁力和演员等详情字段会缺失。")
        else:
            if not detail.urlTemplate.strip():
                add(
                    "warning",
                    "detail.urlTemplate",
                    "详情地址模板为空：需要用列表里取到的完整详情链接，否则相对链接无法拼接。",
                )
            elif not any(
                token in detail.urlTemplate
                for token in ("{externalId}", "{id}", "{code}")
            ):
                add(
                    "warning",
                    "detail.urlTemplate",
                    "详情地址模板里没有 {externalId} / {id} / {code} 占位符：所有条目会请求同一个详情页。",
                )
            magnets = detail.magnets
            has_magnet_rule = bool(
                magnets.magnetSelector.strip()
                or any(rule.selector.strip() for rule in magnets.rules)
                or (magnets.mode == "json" and magnets.magnetPath.strip())
            )
            if not has_magnet_rule:
                add(
                    "error",
                    "detail.magnets.magnetSelector",
                    "磁力规则全为空：采集会全部因为“没有磁力”而被跳过，请至少配置一条磁力选择器。",
                )
            if magnets.mode in ("ajax-html", "json") and not magnets.request.urlTemplate.strip():
                add(
                    "error",
                    "detail.magnets.request.urlTemplate",
                    f"磁力模式是 {magnets.mode}，但磁力接口地址为空：无法请求到磁力数据。",
                )
            gallery = detail.gallery
            if (
                gallery.enabled
                and gallery.mode in ("ajax-html", "json")
                and not gallery.request.urlTemplate.strip()
            ):
                add(
                    "warning",
                    "detail.gallery.request.urlTemplate",
                    f"剧照模式是 {gallery.mode}，但剧照接口地址为空：剧照会取不到。"
                    "填上接口地址，或改成「自动兜底」让它先试详情页与 script。",
                )
            has_click = any(step.selector.strip() for step in definition.detail.clicks)
            if has_click and not playwright_available():
                add(
                    "warning",
                    "detail.clicks",
                    "已配置「渲染后自动点击」，但服务端没有可用的 Playwright："
                    "点击必须由 Playwright 执行，请先运行 "
                    "pip install playwright && playwright install chromium。",
                )
            has_script = bool((detail.script or "").strip())
            if has_script and not playwright_available():
                add(
                    "warning",
                    "detail.script",
                    "已配置「JS 预处理」，但服务端没有可用的 Playwright："
                    "脚本必须在浏览器里执行，请先运行 "
                    "pip install playwright && playwright install chromium。",
                )
            if has_script and (definition.network.renderEngine or "").strip().lower() == "flaresolverr":
                add(
                    "warning",
                    "detail.script",
                    "渲染引擎被固定为 FlareSolverr，它不会执行 JS 预处理："
                    "请把引擎改成 auto 或 playwright。",
                )
            if has_script and re.search(r"querySelector\s*\([^;\n]+\)\s*\.\s*click\s*\(", detail.script):
                add(
                    "warning",
                    "detail.script",
                    "脚本里有 querySelector(...).click()：元素不存在时会因 null 报错。"
                    "建议改成 querySelector(...)?.click()，或使用「渲染后自动点击」规则。",
                )

        return issues

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def parse_list_page(
        self, html: str, page_url: str, definition: CustomSourceDefinition
    ) -> tuple[list[dict[str, Any]], bool]:
        soup = BeautifulSoup(html, "lxml")
        cfg = definition.list
        items: list[dict[str, Any]] = []
        try:
            nodes = soup.select(cfg.itemSelector) if cfg.itemSelector.strip() else []
        except Exception as exc:
            raise ValueError(f"列表条目选择器语法有误: {exc}") from exc
        for node in nodes:
            raw: dict[str, Any] = {}
            for key, rule in cfg.fields.items():
                raw[key] = extract_value(node, rule, page_url)
            item = normalize_movie_item(raw, list_url=page_url)
            if not item.get("title") and not item.get("detailUrl"):
                continue
            items.append(
                self._apply_code_normalize(
                    self._apply_cleanup(item, definition.cleanup), definition.codeNormalize
                )
            )

        if cfg.nextUrlSelector.strip():
            try:
                has_more = soup.select_one(cfg.nextUrlSelector) is not None
            except Exception:
                has_more = bool(nodes)
        elif cfg.hasMoreSelector.strip():
            try:
                has_more = soup.select_one(cfg.hasMoreSelector) is not None
            except Exception:
                has_more = bool(nodes)
        else:
            has_more = bool(nodes)
        return items, has_more

    def parse_detail_html(
        self, html: str, detail_url: str, definition: CustomSourceDefinition
    ) -> dict[str, Any]:
        soup = BeautifulSoup(html, "lxml")
        raw: dict[str, Any] = {}
        for key, rule in definition.detail.fields.items():
            raw[key] = extract_value(soup, rule, detail_url)
        raw["detailUrl"] = raw.get("detailUrl") or detail_url
        raw["detailHtml"] = html
        return self._apply_code_normalize(
            self._apply_cleanup(
                normalize_movie_item(raw, detail_url=detail_url), definition.cleanup
            ),
            definition.codeNormalize,
        )

    def _cleanup_value(self, value: Any, rules: list[TextReplaceRule]) -> Any:
        if isinstance(value, list):
            return [self._cleanup_value(item, rules) for item in value]
        if not isinstance(value, str):
            return value
        text = value
        for rule in rules:
            if not rule.pattern:
                continue
            if rule.regex:
                try:
                    text = re.sub(rule.pattern, rule.replacement, text)
                except re.error:
                    continue
            else:
                text = text.replace(rule.pattern, rule.replacement)
        return text.strip()

    def _apply_cleanup(
        self, item: dict[str, Any], rules: list[TextReplaceRule]
    ) -> dict[str, Any]:
        """对除 URL 外的文本字段应用清洗规则，去掉站点植入的广告前后缀。"""
        if not rules:
            return item
        cleaned = dict(item)
        for key, value in cleaned.items():
            if "url" in key.lower() or key == "detailHtml":
                continue
            cleaned[key] = self._cleanup_value(value, rules)
        return cleaned

    def normalize_code_with_rules(self, code: str, rules: list[TextReplaceRule]) -> str:
        """按规则归一化单个番号：先大写再依次跑规则（采集与存量重写共用）。"""
        text = (code or "").strip().upper()
        if not text:
            return ""
        if rules:
            text = self._cleanup_value(text, rules).strip().upper()
        return text

    def _apply_code_normalize(
        self, item: dict[str, Any], rules: list[TextReplaceRule]
    ) -> dict[str, Any]:
        """番号归一化：先按规则改写（如去掉 FC2 的 PPV 标记），再统一转大写。

        这样 ``fc2-ppv-5015048`` 与 ``fc2-5015048`` 会存成同一个番号，
        后续判重、展示、搜索都不会再出现两种写法。
        """
        code = str(item.get("code") or "").strip()
        if not code:
            return item
        normalized = self.normalize_code_with_rules(code, rules)
        if not normalized or normalized == item.get("code"):
            return item
        return {**item, "code": normalized}

    def _resolve_vars(
        self,
        cfg: MagnetConfig | GalleryConfig,
        *,
        detail_html: str,
        detail_item: dict[str, Any],
        list_item: dict[str, Any],
        detail_url: str,
    ) -> dict[str, str]:
        mapping: dict[str, str] = {
            "detailUrl": detail_url,
            "baseUrl": detail_url,
            "externalId": str(detail_item.get("externalId") or ""),
            "code": str(detail_item.get("code") or list_item.get("code") or ""),
            "title": str(detail_item.get("title") or list_item.get("title") or ""),
        }
        for var in cfg.vars:
            value: Any = ""
            if var.source == "detail-html":
                value = _apply_regex(detail_html, var.regex, var.group) if var.regex else ""
            elif var.source == "detail-field":
                value = detail_item.get(var.field, "")
                if var.regex:
                    value = _apply_regex(_to_text(value), var.regex, var.group)
            elif var.source == "list-field":
                value = list_item.get(var.field, "")
                if var.regex:
                    value = _apply_regex(_to_text(value), var.regex, var.group)
            elif var.source == "fixed":
                value = var.value
            elif var.source == "random":
                low, high = int(var.min), int(var.max)
                if high < low:
                    low, high = high, low
                value = random.randint(low, high)
            elif var.source == "now":
                value = datetime.now().strftime(str(var.value or "%Y-%m-%d"))
            mapping[var.name] = _to_text(value)
            mapping[var.name] = str(mapping[var.name])
        return mapping

    def _substitute(self, value: Any, mapping: dict[str, str]) -> Any:
        if isinstance(value, str):
            result = value
            for key, replacement in mapping.items():
                result = result.replace("{" + key + "}", replacement)
            return result
        if isinstance(value, dict):
            return {k: self._substitute(v, mapping) for k, v in value.items()}
        if isinstance(value, list):
            return [self._substitute(v, mapping) for v in value]
        return value

    def _magnet_rules(self, cfg: MagnetConfig) -> list[MagnetRule]:
        """基础规则 + 附加规则，按配置顺序尝试。"""
        rules: list[MagnetRule] = []
        if cfg.magnetSelector.strip():
            rules.append(
                MagnetRule(
                    selector=cfg.magnetSelector,
                    attr=cfg.magnetAttr or "href",
                    regex=cfg.magnetRegex,
                    decode=cfg.magnetDecode,
                )
            )
        for rule in cfg.rules:
            if rule.selector.strip():
                rules.append(rule)
        return rules

    def _collect_row_magnets(
        self,
        row: Any,
        rules: list[MagnetRule],
        seen: set[str],
    ) -> list[tuple[str, str]]:
        """在一行/整页范围内应用全部规则，返回 [(uri, 文本)]。"""
        found: list[tuple[str, str]] = []
        for rule in rules:
            try:
                links = row.select(rule.selector)
            except Exception:
                continue
            for link in links:
                uri = _format_magnet(
                    link.get(rule.attr or "href"), regex=rule.regex, decode=rule.decode
                )
                if not uri.startswith("magnet:") or uri in seen:
                    continue
                seen.add(uri)
                found.append((uri, link.get_text(" ", strip=True)))
        return found

    def parse_magnet_html(
        self, html: str, cfg: MagnetConfig, page_url: str
    ) -> list[dict[str, Any]]:
        soup = BeautifulSoup(html, "lxml")
        rules = self._magnet_rules(cfg)
        if not rules:
            return []
        if not cfg.itemSelector.strip():
            # 未配置条目容器时，直接收集页面内所有磁力链接
            magnets: list[dict[str, Any]] = []
            for uri, text in self._collect_row_magnets(soup, rules, set()):
                magnets.append(
                    {"uri": uri, "name": text, "sizeText": "", "sizeBytes": 0}
                )
            return magnets
        try:
            rows = soup.select(cfg.itemSelector)
        except Exception as exc:
            raise ValueError(f"磁力条目选择器语法有误: {exc}") from exc
        magnets = []
        seen: set[str] = set()
        for row in rows:
            row_magnets = self._collect_row_magnets(row, rules, seen)
            if not row_magnets:
                continue
            if cfg.nameSelector.strip():
                name = extract_value(row, FieldRule(selector=cfg.nameSelector), page_url)
            else:
                name = row_magnets[0][1]
            size_text = ""
            if cfg.sizeSelector.strip():
                size_text = extract_value(row, FieldRule(selector=cfg.sizeSelector), page_url)
            for uri, _text in row_magnets:
                magnets.append(
                    {
                        "uri": uri,
                        "name": _to_text(name).strip(),
                        "sizeText": _to_text(size_text).strip(),
                        "sizeBytes": parse_size_bytes(_to_text(size_text)),
                    }
                )
        return magnets

    def parse_magnet_json(self, data: Any, cfg: MagnetConfig) -> list[dict[str, Any]]:
        items = get_json_path(data, cfg.itemsPath) if cfg.itemsPath else data
        if items is None:
            return []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            return []
        magnets: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in items:
            if isinstance(entry, str):
                uri, name, size_text, size_bytes = entry, "", "", 0
            elif isinstance(entry, dict):
                uri = _format_magnet(
                    get_json_path(entry, cfg.magnetPath),
                    regex=cfg.magnetRegex,
                    decode=cfg.magnetDecode,
                )
                name = _to_text(get_json_path(entry, cfg.namePath))
                size_text = _to_text(get_json_path(entry, cfg.sizePath))
                try:
                    size_bytes = int(get_json_path(entry, cfg.sizeBytesPath) or 0)
                except (TypeError, ValueError):
                    size_bytes = 0
                if not size_bytes:
                    size_bytes = parse_size_bytes(size_text)
            else:
                continue
            if not uri.startswith("magnet:") or uri in seen:
                continue
            seen.add(uri)
            magnets.append({"uri": uri, "name": name, "sizeText": size_text, "sizeBytes": size_bytes})
        return magnets

    # ------------------------------------------------------------------
    # 详情剧照（点击按钮后才动态插入 / 单独接口返回）
    # ------------------------------------------------------------------
    def _normalize_gallery_urls(
        self, values: list[Any], base_url: str, *, require_image: bool = True
    ) -> list[str]:
        """去重、补全相对地址；script 兜底时额外要求看起来像图片地址。"""
        result: list[str] = []
        seen: set[str] = set()
        for value in values:
            text = _to_text(value).strip()
            if not text:
                continue
            if not text.startswith(("http://", "https://", "//")):
                text = urljoin(base_url, text)
            if require_image and not _IMAGE_EXT_RE.search(text):
                continue
            if text in seen:
                continue
            seen.add(text)
            result.append(text)
            if len(result) >= 60:
                break
        return result

    def _gallery_rule(self, definition: CustomSourceDefinition) -> FieldRule:
        """剧照的选择器/属性统一取 detail.fields["galleryUrls"]，没配时用内置默认。"""
        rule = (definition.detail.fields or {}).get("galleryUrls")
        if rule is not None and rule.selector.strip():
            return FieldRule(
                selector=rule.selector,
                attr=rule.attr or "href",
                regex=rule.regex,
                decode=rule.decode,
                multiple=True,
            )
        return FieldRule(
            selector=_GALLERY_DEFAULT_SELECTOR,
            attr="href",
            multiple=True,
        )

    def parse_gallery_html(
        self, html: str, definition: CustomSourceDefinition, page_url: str
    ) -> list[str]:
        """从 HTML 里按「剧照规则」取剧照地址（详情页或剧照接口返回的 HTML 都用它）。"""
        soup = BeautifulSoup(html, "lxml")
        rule = self._gallery_rule(definition)
        try:
            nodes = soup.select(rule.selector)
        except Exception as exc:
            raise ValueError(f"剧照选择器语法有误: {exc}") from exc
        if not nodes:
            return []
        values = extract_value(soup, rule, page_url)
        return self._normalize_gallery_urls(
            _to_list(values), page_url, require_image=False
        )

    def parse_gallery_script(self, html: str, cfg: GalleryConfig, page_url: str) -> list[str]:
        """兜底：从 <script> 里的图片数组直接正则提取（点击才插入 DOM 的站点常这么存）。"""
        pattern = cfg.scriptRegex.strip() or _GALLERY_SCRIPT_RE
        try:
            matches = re.findall(pattern, html)
        except re.error:
            return []
        values: list[Any] = []
        for match in matches:
            values.append(match if isinstance(match, str) else next((m for m in match if m), ""))
        return self._normalize_gallery_urls(values, page_url)

    def parse_gallery_json(self, data: Any, cfg: GalleryConfig, page_url: str) -> list[str]:
        items = get_json_path(data, cfg.itemsPath) if cfg.itemsPath else data
        if items is None:
            return []
        if isinstance(items, (str, dict)):
            items = [items]
        if not isinstance(items, list):
            return []
        values: list[Any] = []
        for entry in items:
            if isinstance(entry, str):
                values.append(entry)
                continue
            if not isinstance(entry, dict):
                continue
            if cfg.imagePath:
                values.append(get_json_path(entry, cfg.imagePath))
                continue
            # 没配字段时，取该条里第一个看起来像图片地址的值
            for value in entry.values():
                if isinstance(value, str) and _IMAGE_EXT_RE.search(value):
                    values.append(value)
                    break
        return self._normalize_gallery_urls(values, page_url, require_image=False)

    def _detail_click_steps(self, definition: CustomSourceDefinition) -> list[dict[str, Any]]:
        """详情页「渲染后自动点击」的规则列表（按配置顺序执行，与剧照无关）。"""
        return [
            {
                "selector": step.selector.strip(),
                "waitMs": max(200, int(step.waitMs or 800)),
                "sleepMs": max(0, int(step.sleepMs or 0)),
            }
            for step in definition.detail.clicks
            if step.selector.strip()
        ]

    def _detail_render_args(self, definition: CustomSourceDefinition) -> dict[str, Any]:
        """详情页需要「渲染后点击 / JS 预处理」时返回渲染参数，否则返回空 dict。"""
        args: dict[str, Any] = {}
        steps = self._detail_click_steps(definition)
        if steps:
            args["click_steps"] = steps
        script = (definition.detail.script or "").strip()
        if script:
            args["page_script"] = script
        return args

    async def _collect_gallery(
        self,
        definition: CustomSourceDefinition,
        *,
        source_key: str,
        detail_html: str,
        detail_item: dict[str, Any],
        list_item: dict[str, Any],
        detail_url: str,
        trace_out: dict[str, Any] | None = None,
    ) -> list[str]:
        """按「静态 HTML → script 正则 → 剧照接口」的顺序兜底取剧照。

        ``trace_out`` 用于给向导回显命中的是哪一步（html / script / request / none）。
        """

        def mark(step: str) -> None:
            if trace_out is not None:
                trace_out["step"] = step

        cfg = definition.detail.gallery
        if not cfg.enabled:
            mark("none")
            return []

        # 1. 详情页 HTML：剧照规则（detail.fields["galleryUrls"]）在解析详情时已经跑过，
        #    这里直接看结果，有就不再兜底，避免重复解析同一份 DOM。
        existing = _to_list(detail_item.get("galleryUrls")) if detail_item else []
        if existing and cfg.mode in ("html", "auto"):
            mark("html")
            return existing

        # 2. <script> 里的图片数组兜底（仅 auto 模式）
        if cfg.mode == "auto":
            urls = self.parse_gallery_script(detail_html, cfg, detail_url)
            # script 里通常也带着封面图，排除掉；只剩 1 张时视为误命中，不采用
            cover = _to_text(detail_item.get("coverUrl") or list_item.get("coverUrl") or "").strip()
            if cover:
                urls = [u for u in urls if u != cover]
            if len(urls) >= 2:
                mark("script")
                return urls

        if cfg.mode == "html" or not cfg.request.urlTemplate.strip():
            mark("none")
            return []

        # 3. 剧照接口（复用磁力的参数提取与请求模板）
        # 剧照接口多半和磁力接口共用同一批参数（gid / uc ...），没单独配置时直接复用磁力的变量
        vars_cfg = cfg if cfg.vars else definition.detail.magnets
        mapping = self._resolve_vars(
            vars_cfg,
            detail_html=detail_html,
            detail_item=detail_item,
            list_item=list_item,
            detail_url=detail_url,
        )
        mapping["baseUrl"] = definition.baseUrl.strip() or detail_url
        url = self._substitute(cfg.request.urlTemplate, mapping)
        if not url:
            return []
        url = urljoin(detail_url, str(url))
        headers = {
            k: str(self._substitute(v, mapping))
            for k, v in (cfg.request.headers or {}).items()
        }
        body = self._substitute(cfg.request.body, mapping) if cfg.request.body else None
        text = await self._fetch_text(
            str(url),
            source_key=source_key,
            definition=definition,
            referer=detail_url,
            method=cfg.request.method,
            body=body if isinstance(body, dict) else None,
            extra_headers=headers,
        )
        if cfg.mode == "json":
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"剧照接口返回的不是有效 JSON: {exc}") from exc
            urls = self.parse_gallery_json(data, cfg, detail_url)
        else:
            urls = self.parse_gallery_html(text, definition, detail_url)
        mark("request" if urls else "none")
        return urls

    async def _collect_magnets(
        self,
        definition: CustomSourceDefinition,
        *,
        source_key: str,
        detail_html: str,
        detail_item: dict[str, Any],
        list_item: dict[str, Any],
        detail_url: str,
    ) -> list[dict[str, Any]]:
        cfg = definition.detail.magnets
        if cfg.mode == "html" and not cfg.request.urlTemplate.strip():
            return self.parse_magnet_html(detail_html, cfg, detail_url)

        mapping = self._resolve_vars(
            cfg,
            detail_html=detail_html,
            detail_item=detail_item,
            list_item=list_item,
            detail_url=detail_url,
        )
        mapping["baseUrl"] = definition.baseUrl.strip() or detail_url
        url = self._substitute(cfg.request.urlTemplate, mapping)
        if not url:
            return []
        url = urljoin(detail_url, str(url))
        headers = {k: str(self._substitute(v, mapping)) for k, v in (cfg.request.headers or {}).items()}
        body = self._substitute(cfg.request.body, mapping) if cfg.request.body else None
        html_or_text = await self._fetch_text(
            str(url),
            source_key=source_key,
            definition=definition,
            referer=detail_url,
            method=cfg.request.method,
            body=body if isinstance(body, dict) else None,
            extra_headers=headers,
        )
        if cfg.mode == "json":
            try:
                data = json.loads(html_or_text)
            except json.JSONDecodeError as exc:
                raise ValueError(f"磁力接口返回的不是有效 JSON: {exc}") from exc
            return self.parse_magnet_json(data, cfg)
        return self.parse_magnet_html(html_or_text, cfg, detail_url)

    # ------------------------------------------------------------------
    # Execution (plugin protocol compatible)
    # ------------------------------------------------------------------
    async def execute_list(
        self,
        source_id: str,
        definition: CustomSourceDefinition,
        *,
        page: int,
        keyword: str = "",
        url_override: str = "",
    ) -> dict[str, Any]:
        page = max(1, int(page))
        target_url = self.build_list_url(definition, page, keyword, url_override)
        if not target_url:
            raise ValueError("列表 URL 模板为空，请先配置列表地址")
        html = await self._fetch_text(target_url, source_key=source_id, definition=definition)
        items, has_more = self.parse_list_page(html, target_url, definition)
        return {"sourceId": source_id, "page": page, "hasMore": has_more, "items": items}

    async def execute_detail(
        self,
        source_id: str,
        definition: CustomSourceDefinition,
        *,
        external_id: str,
        detail_url: str = "",
        list_item: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        item_ctx = list_item or {}
        target_url = self.build_detail_url(definition, external_id, detail_url, item_ctx)
        if not target_url:
            raise ValueError("详情页 URL 为空，无法抓取详情")
        html = await self._fetch_text(
            target_url,
            source_key=source_id,
            definition=definition,
            referer=target_url,
            **self._detail_render_args(definition),
        )
        detail = self.parse_detail_html(html, target_url, definition)
        # 列表页已有的字段作为兜底，详情页抓到的非空字段优先
        merged = {**item_ctx, **{k: v for k, v in detail.items() if v not in ("", [], None)}}
        merged["detailUrl"] = target_url
        merged["detailHtml"] = html
        merged["externalId"] = (
            _to_text(merged.get("externalId"))
            or external_id
            or (urlparse(target_url).path.rstrip("/").split("/")[-1])
        )
        merged["magnets"] = await self._collect_magnets(
            definition,
            source_key=source_id,
            detail_html=html,
            detail_item=merged,
            list_item=item_ctx,
            detail_url=target_url,
        )
        # 剧照：静态 HTML 取不到时再去请求剧照接口 / 扫 script，取到才覆盖
        gallery_urls = await self._collect_gallery(
            definition,
            source_key=source_id,
            detail_html=html,
            detail_item=merged,
            list_item=item_ctx,
            detail_url=target_url,
        )
        if gallery_urls:
            # 规则字段已经抓到更多时保留原结果，避免被 script 兜底误覆盖
            if len(gallery_urls) > len(_to_list(merged.get("galleryUrls"))):
                merged["galleryUrls"] = gallery_urls
        return {"sourceId": source_id, "page": 1, "hasMore": False, "items": [merged]}

    async def execute(self, source_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Entry point used by MovieService when ``sourceId`` starts with ``custom_``."""
        definition = self.ensure_definition(source_id)
        action = str(payload.get("action") or "list")
        if action == "detail":
            return await self.execute_detail(
                source_id,
                definition,
                external_id=str(payload.get("externalId") or ""),
                detail_url=str(payload.get("detailUrl") or ""),
                list_item=payload.get("listItem") or {},
            )
        return await self.execute_list(
            source_id,
            definition,
            page=int(payload.get("page") or 1),
            keyword=str(payload.get("keyword") or "").strip(),
            url_override=str(payload.get("url") or ""),
        )

    # ------------------------------------------------------------------
    # Wizard helpers
    # ------------------------------------------------------------------
    async def fetch_html(self, url: str, definition: CustomSourceDefinition | None = None) -> dict[str, Any]:
        if not url.strip():
            return {"ok": False, "message": "请输入要抓取的 URL", "html": ""}
        defn = definition or CustomSourceDefinition()
        meta: dict[str, Any] = {}
        render_args = self._detail_render_args(defn)
        click_steps = render_args.get("click_steps") or []
        has_script = bool(render_args.get("page_script"))
        click_all_failed = False
        try:
            try:
                # 配了「渲染后自动点击 / JS 预处理」时，预览抓到的就是处理完的最终 DOM
                html = await self._fetch_text(
                    url.strip(),
                    source_key="__wizard__",
                    definition=defn,
                    meta_out=meta,
                    **render_args,
                )
            except RuntimeError as exc:
                # 抓的可能不是详情页（页面上没有那个按钮）：退回不点击，但要说清楚
                if not click_steps or "点击规则全部失败" not in str(exc):
                    raise
                html = await self._fetch_text(
                    url.strip(), source_key="__wizard__", definition=defn, meta_out=meta,
                    **({"page_script": render_args["page_script"]} if has_script else {}),
                )
                click_all_failed = True
            engine = str(meta.get("engine") or "")
            suffix = f"（{engine} 渲染）" if engine else ""
            click_note = ""
            if click_steps:
                total = len(click_steps)
                failed_clicks = meta.get("clickFailed") or []
                if click_all_failed:
                    click_note = f"，但 {total} 条点击规则全部未命中，下面是未点击的页面"
                else:
                    click_note = f"，已按 {total} 条点击规则执行"
                    if failed_clicks:
                        click_note += f"（{len(failed_clicks)} 条未命中）"
            if has_script:
                click_note += "，已执行 JS 预处理"
            message = f"抓取成功，共 {len(html)} 字符{suffix}{click_note}"
            return {
                "ok": True,
                "message": message,
                "html": html,
                "engine": engine,
                "clickFailed": click_all_failed,
            }
        except Exception as exc:  # noqa: BLE001 - surfaced to wizard
            return {"ok": False, "message": f"抓取失败: {exc}", "html": "", "engine": ""}

    async def test_list(
        self,
        definition: CustomSourceDefinition,
        *,
        page: int = 1,
        url: str = "",
    ) -> dict[str, Any]:
        try:
            target_url = self.build_list_url(definition, page, "", url)
            if not target_url:
                return {"ok": False, "message": "列表 URL 为空", "items": [], "itemCount": 0}
            html = await self._fetch_text(target_url, source_key="__wizard__", definition=definition)
            items, has_more = self.parse_list_page(html, target_url, definition)
            missing = []
            if items:
                for key in LIST_REQUIRED_FIELDS:
                    if not _to_text(items[0].get(key)):
                        missing.append(key)
            return {
                "ok": bool(items),
                "message": (
                    f"命中 {len(items)} 条数据"
                    if items
                    else "未命中任何数据，请检查条目选择器与字段规则"
                ),
                "itemCount": len(items),
                "hasMore": has_more,
                "items": items[:5],
                "missingFields": missing,
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"测试失败: {exc}", "items": [], "itemCount": 0}

    async def test_detail(
        self,
        definition: CustomSourceDefinition,
        *,
        detail_url: str = "",
        list_item: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            if not detail_url.strip():
                return {"ok": False, "message": "请填写详情页 URL 或先测试列表规则", "fields": {}}
            html = await self._fetch_text(
                detail_url.strip(),
                source_key="__wizard__",
                definition=definition,
                **self._detail_render_args(definition),
            )
            detail = self.parse_detail_html(html, detail_url.strip(), definition)
            magnets = await self._collect_magnets(
                definition,
                source_key="__wizard__",
                detail_html=html,
                detail_item=detail,
                list_item=list_item or {},
                detail_url=detail_url.strip(),
            )
            detail["magnets"] = magnets
            # 剧照：让向导能直接看到“点击后才出现”的图片有没有被兜底抓到
            gallery_urls = await self._collect_gallery(
                definition,
                source_key="__wizard__",
                detail_html=html,
                detail_item=detail,
                list_item=list_item or {},
                detail_url=detail_url.strip(),
            )
            if gallery_urls and len(gallery_urls) > len(_to_list(detail.get("galleryUrls"))):
                detail["galleryUrls"] = gallery_urls
            # 整页 HTML 单独用 html 字段返回给渲染预览，不要混在字段结果里
            detail.pop("detailHtml", None)
            expected = ("code", "title", "actors", "tags", "releaseDate", "studio", "coverUrl")
            missing = [key for key in expected if not detail.get(key)]
            return {
                "ok": bool(detail.get("title") or detail.get("code")),
                "message": f"详情规则命中，提取到 {len(magnets)} 条磁力"
                + (f"，{len(_to_list(detail.get('galleryUrls')))} 张剧照"
                   if detail.get("galleryUrls") else ""),
                "fields": detail,
                "magnets": magnets,
                "missingFields": missing,
                # 点击规则执行完的最终 DOM：前台直接渲染出来，方便对照选择器
                "html": html,
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "message": f"测试失败: {exc}", "fields": {}, "magnets": []}

    async def test_magnet_request(
        self,
        definition: CustomSourceDefinition,
        *,
        detail_url: str = "",
        list_item: dict[str, Any] | None = None,
        raw_limit: int = 20000,
    ) -> dict[str, Any]:
        """Fetch the magnet endpoint and return the raw body for debugging.

        Unlike :meth:`test_detail`, this keeps the unparsed response (JSON or
        HTML) and the resolved variable values so the wizard can show exactly
        what the API returned when a rule does not match.
        """
        cfg = definition.detail.magnets
        base: dict[str, Any] = {
            "ok": False,
            "message": "",
            "mode": cfg.mode,
            "sentUrl": "",
            "requestUrl": "",
            "statusCode": 0,
            "contentType": "",
            "raw": "",
            "rawTruncated": False,
            "variables": {},
            "magnets": [],
            "magnetCount": 0,
        }
        if not detail_url.strip():
            return {**base, "message": "请填写详情页 URL 或先测试列表规则"}

        target = detail_url.strip()
        try:
            detail_html = await self._fetch_text(
                target, source_key="__wizard__", definition=definition
            )
        except Exception as exc:  # noqa: BLE001
            return {**base, "message": f"详情页抓取失败: {exc}"}

        # 磁力直接写在详情页时，无需请求接口，直接测试选择器
        if cfg.mode == "html" and not cfg.request.urlTemplate.strip():
            magnets = self.parse_magnet_html(detail_html, cfg, target)
            return {
                **base,
                "ok": bool(magnets),
                "message": (
                    f"详情页 HTML 命中 {len(magnets)} 条磁力"
                    if magnets
                    else "详情页 HTML 未命中磁力，请检查条目/磁力选择器"
                ),
                "requestUrl": target,
                "statusCode": 200,
                "contentType": "text/html",
                "raw": detail_html[:raw_limit],
                "rawTruncated": len(detail_html) > raw_limit,
                "magnets": magnets[:20],
                "magnetCount": len(magnets),
            }

        detail_item = self.parse_detail_html(detail_html, target, definition)
        mapping = self._resolve_vars(
            cfg,
            detail_html=detail_html,
            detail_item=detail_item,
            list_item=list_item or {},
            detail_url=target,
        )
        mapping["baseUrl"] = definition.baseUrl.strip() or target
        sent_url = urljoin(target, str(self._substitute(cfg.request.urlTemplate, mapping)))
        if not sent_url:
            return {
                **base,
                "message": "接口地址模板为空，请先填写请求地址",
                "variables": mapping,
            }
        headers = {
            k: str(self._substitute(v, mapping)) for k, v in (cfg.request.headers or {}).items()
        }
        body = self._substitute(cfg.request.body, mapping) if cfg.request.body else None
        try:
            result = await self._fetch_text(
                sent_url,
                source_key="__wizard__",
                definition=definition,
                referer=target,
                method=cfg.request.method,
                body=body if isinstance(body, dict) else None,
                extra_headers=headers,
                with_meta=True,
            )
        except Exception as exc:  # noqa: BLE001
            return {
                **base,
                "message": f"接口请求失败: {exc}",
                "sentUrl": sent_url,
                "requestUrl": sent_url,
                "variables": mapping,
            }

        text, status_code, content_type, final_url = result  # type: ignore[misc]
        magnets: list[dict[str, Any]] = []
        parse_error = ""
        if cfg.mode == "json":
            try:
                magnets = self.parse_magnet_json(json.loads(text), cfg)
            except json.JSONDecodeError as exc:
                parse_error = f"返回不是有效 JSON: {exc}"
        else:
            try:
                magnets = self.parse_magnet_html(text, cfg, final_url)
            except Exception as exc:  # noqa: BLE001
                parse_error = f"HTML 解析失败: {exc}"

        if parse_error:
            message = parse_error
        elif magnets:
            message = f"接口 HTTP {status_code}，解析到 {len(magnets)} 条磁力"
        elif not text.strip():
            message = f"接口 HTTP {status_code}，但返回内容为空"
        else:
            message = f"接口 HTTP {status_code}，但未解析到磁力，请对照原始返回检查路径/选择器"

        return {
            **base,
            "ok": bool(magnets),
            "message": message,
            "sentUrl": sent_url,
            "requestUrl": final_url,
            "statusCode": status_code,
            "contentType": content_type,
            "raw": text[:raw_limit],
            "rawTruncated": len(text) > raw_limit,
            "variables": mapping,
            "magnets": magnets[:20],
            "magnetCount": len(magnets),
        }

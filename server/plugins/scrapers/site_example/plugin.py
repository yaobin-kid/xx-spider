"""Built-in example scraper plugin conforming to Section 6.1 protocol."""

from __future__ import annotations

import base64
import struct
import zlib
from typing import Any


def _make_png_data_url(r: int, g: int, b: int) -> str:
    """Generate a valid minimal 160x220 PNG cover image as a data URI for offline testing."""
    width, height = 160, 220

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack("!I", len(data))
            + tag
            + data
            + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # filter type 0
        shade = int((y / height) * 55)
        rr = max(0, min(255, r - shade))
        gg = max(0, min(255, g - shade))
        bb = max(0, min(255, b - shade))
        raw_rows.extend(bytes((rr, gg, bb)) * width)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), 6)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")


_SAMPLE_CATALOG: list[dict[str, Any]] = [
    {
        "externalId": "EX-2026-001",
        "title": "[EX-2026-001] 霓虹夜曲 · 4K 修复珍藏版",
        "detailUrl": "https://example.com/movie/EX-2026-001",
        "coverUrl": _make_png_data_url(62, 92, 168),
        "coverReferer": "https://example.com/movie/EX-2026-001",
        "tags": ["4K", "中文字幕", "2026", "剧情"],
        "magnets": [
            {
                "uri": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567&dn=EX-2026-001.2160p.mp4",
                "name": "EX-2026-001.2160p.HDR.mp4",
                "sizeText": "4.2 GB",
                "sizeBytes": 4509715660,
            },
            {
                "uri": "magnet:?xt=urn:btih:1123456789abcdef0123456789abcdef01234567&dn=EX-2026-001.1080p.mp4",
                "name": "EX-2026-001.1080p.mp4",
                "sizeText": "1.9 GB",
                "sizeBytes": 2040109465,
            },
        ],
    },
    {
        "externalId": "EX-2026-002",
        "title": "[EX-2026-002] 海风往事 · 导演剪辑版",
        "detailUrl": "https://example.com/movie/EX-2026-002",
        "coverUrl": _make_png_data_url(164, 72, 102),
        "coverReferer": "https://example.com/movie/EX-2026-002",
        "tags": ["HD", "无码", "2026", "高分"],
        "magnets": [
            {
                "uri": "magnet:?xt=urn:btih:2223456789abcdef0123456789abcdef01234567&dn=EX-2026-002.1080p.mkv",
                "name": "EX-2026-002.1080p.mkv",
                "sizeText": "2.8 GB",
                "sizeBytes": 3006477107,
            }
        ],
    },
    {
        "externalId": "EX-2026-003",
        "title": "[EX-2026-003] 午夜电台 · 特别篇",
        "detailUrl": "https://example.com/movie/EX-2026-003",
        "coverUrl": _make_png_data_url(58, 138, 122),
        "coverReferer": "https://example.com/movie/EX-2026-003",
        "tags": ["HD", "中文字幕", "悬疑"],
        "magnets": [
            {
                "uri": "magnet:?xt=urn:btih:3323456789abcdef0123456789abcdef01234567&dn=EX-2026-003.mp4",
                "name": "EX-2026-003.1080p.mp4",
                "sizeText": "2.1 GB",
                "sizeBytes": 2254857830,
            }
        ],
    },
]


def _render_detail_html(item: dict[str, Any]) -> str:
    tags_html = "".join(f"<span class='tag'>{t}</span>" for t in item["tags"])
    magnets_html = "".join(
        f"<li><code>{m['name']}</code> ({m['sizeText']})<br/><small>{m['uri']}</small></li>"
        for m in item["magnets"]
    )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>{item['title']} - 本地详情页快照</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #111827; color: #e5e7eb; padding: 24px; line-height: 1.6; }}
  .card {{ max-width: 780px; margin: 0 auto; background: #1f2937; border-radius: 12px; padding: 24px; border: 1px solid #374151; }}
  h1 {{ font-size: 20px; margin-top: 0; color: #f9fafb; }}
  .tag {{ display: inline-block; background: #374151; color: #93c5fd; padding: 2px 10px; border-radius: 999px; font-size: 12px; margin-right: 6px; }}
  ul {{ padding-left: 18px; }}
  li {{ margin-bottom: 10px; word-break: break-all; }}
  small {{ color: #9ca3af; }}
</style>
</head>
<body>
  <div class="card">
    <h1>{item['title']}</h1>
    <p>番号/外部ID：<strong>{item['externalId']}</strong></p>
    <p>标签：{tags_html}</p>
    <p>原始详情地址：<a href="{item['detailUrl']}" style="color:#60a5fa">{item['detailUrl']}</a></p>
    <h3>可用磁力资源</h3>
    <ul>{magnets_html}</ul>
    <p><small>由 site_example 插件采集并本地快照留存。</small></p>
  </div>
</body>
</html>"""


async def run(payload: dict[str, Any]) -> dict[str, Any]:
    """Handle Section 6.1 list/detail scraping requests."""
    action = payload.get("action", "list")
    keyword = str(payload.get("keyword") or "").strip().lower()
    external_id = str(payload.get("externalId") or "").strip()
    page = int(payload.get("page") or 1)

    if action == "detail":
        matched = [
            {**it, "detailHtml": _render_detail_html(it)}
            for it in _SAMPLE_CATALOG
            if it["externalId"] == external_id
        ]
        return {"sourceId": "site_example", "page": 1, "hasMore": False, "items": matched}

    filtered = [
        {**it, "detailHtml": _render_detail_html(it)}
        for it in _SAMPLE_CATALOG
        if not keyword
        or keyword in it["title"].lower()
        or keyword in it["externalId"].lower()
        or any(keyword in t.lower() for t in it["tags"])
    ]
    return {
        "sourceId": "site_example",
        "page": page,
        "hasMore": False,
        "items": filtered if page == 1 else [],
    }

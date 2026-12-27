"""Tests for user-defined custom scraper sources (rules, API magnets, gating)."""

from __future__ import annotations

import base64
import base64
import asyncio
import copy
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from bs4 import BeautifulSoup

from server.app.config import Settings
from server.app.main import create_app
from server.app.models import (
    CustomNetworkConfig,
    CustomSourceDefinition,
    MagnetConfig,
    MagnetRule,
    TextReplaceRule,
)
from server.app.services.custom_scraper_service import (
    _best_image_src,
    _inline_decoded_html,
    _pick_largest_srcset,
    apply_page_to_url,
    extract_value,
)
from server.app.services.movie_service import site_group_key
from server.app.db import utc_now_iso


@pytest.fixture()
def test_client(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "data"
    settings = Settings(
        repo_root=REPO_ROOT,
        data_dir=data_dir,
        db_path=data_dir / "db" / "test.db",
        covers_dir=data_dir / "covers",
        details_dir=data_dir / "details",
        plugins_dir=REPO_ROOT / "server" / "plugins",
        web_dist_dir=REPO_ROOT / "web" / "dist",
        secret_key="test-secret-key-for-custom-sources",
        token_ttl_seconds=3600,
        default_admin_user="admin",
        default_admin_password="test-password-123",
        enable_scheduler=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _login_headers(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"username": "admin", "password": "test-password-123"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


LIST_HTML = """
<html><body>
  <div class="item">
    <a class="title" href="http://mock.local/detail/AAA-001">AAA-001 标题一</a>
    <img class="cover" src="/covers/aaa.jpg" title="AAA-001 标题一">
    <span class="date">2026-12-01</span>
  </div>
  <div class="item">
    <a class="title" href="http://mock.local/detail/BBB-002">BBB-002 标题二</a>
    <img class="cover" src="/covers/bbb.jpg" title="BBB-002 标题二">
    <span class="date">2026-12-02</span>
  </div>
  <a id="next" href="/page/2">下一页</a>
</body></html>
"""

DETAIL_WITH_MAGNET = """
<html><body>
  <h1>AAA-001 标题一</h1>
  <div class="meta">
    <p class="code">識別碼: AAA-001</p>
    <p class="date">2026-12-01</p>
    <p class="studio">测试片商</p>
  </div>
  <div class="actors"><a class="star">演员甲</a><a class="star">演员乙</a></div>
  <div class="tags"><a class="tag">标签一</a><a class="tag">标签二</a></div>
  <div class="bigImage"><img src="/covers/aaa_big.jpg"></div>
  <div id="sample-waterfall">
    <a class="sample-box" href="/pics/sample1.jpg"></a>
    <a class="sample-box" href="/pics/sample2.jpg"></a>
  </div>
  <script>var gid = 12561856971; var uc = 1;</script>
</body></html>
"""

DETAIL_WITHOUT_MAGNET = """
<html><body>
  <h1>BBB-002 标题二</h1>
  <div class="meta"><p class="code">識別碼: BBB-002</p></div>
</body></html>
"""

AJAX_MAGNET_HTML = """
<table>
<tr><td><a href="magnet:?xt=urn:btih:062FC78041166BB305AE2935331F8EB1FCDB231D">磁力一.mp4</a></td>
<td>4.08GB</td><td>2026-11-28</td></tr>
<tr><td><a href="magnet:?xt=urn:btih:D8A0519BA13B3ECC63E39ADB371CB9E6DF2E2AAA">磁力二.mp4</a></td>
<td>1005.11MB</td><td>2026-11-27</td></tr>
</table>
"""

DEFINITION = {
    "baseUrl": "http://mock.local",
    "list": {
        "urlTemplate": "http://mock.local/list/page/{page}",
        "firstPageUrl": "http://mock.local/list",
        "itemSelector": "div.item",
        "fields": {
            "detailUrl": {"selector": "a.title", "attr": "href"},
            "title": {"selector": "a.title", "attr": "text"},
            "code": {"selector": "span.date", "attr": "text", "regex": "(\\d{4}-\\d{2}-\\d{2})"},
            "coverUrl": {"selector": "img.cover", "attr": "src"},
            "releaseDate": {"selector": "span.date", "attr": "text"},
        },
        "hasMoreSelector": "a#next",
        "maxPages": 1,
    },
    "detail": {
        "enabled": True,
        "fields": {
            "code": {"selector": "p.code", "attr": "text", "regex": "[:：]\\s*(\\S+)"},
            "title": {"selector": "h1", "attr": "text"},
            "releaseDate": {"selector": "p.date", "attr": "text"},
            "studio": {"selector": "p.studio", "attr": "text"},
            "actors": {"selector": "div.actors a.star", "attr": "text", "multiple": True},
            "tags": {"selector": "div.tags a.tag", "attr": "text", "multiple": True},
            "coverUrl": {"selector": "div.bigImage img", "attr": "src"},
            "galleryUrls": {
                "selector": "#sample-waterfall a.sample-box",
                "attr": "href",
                "multiple": True,
            },
        },
        "magnets": {
            "mode": "ajax-html",
            "request": {
                "urlTemplate": "http://mock.local/ajax/magnets?gid={gid}&uc={uc}&floor={floor}",
                "method": "GET",
            },
            "vars": [
                {"name": "gid", "source": "detail-html", "regex": "gid\\s*=\\s*(\\d+)"},
                {"name": "uc", "source": "detail-html", "regex": "uc\\s*=\\s*(\\d+)"},
                {"name": "floor", "source": "random", "min": 1, "max": 10},
            ],
            "itemSelector": "tr",
            "magnetSelector": "a[href^='magnet:']",
            "sizeSelector": "td:nth-of-type(2)",
        },
    },
    "network": {"useProxy": False, "useFlareSolverr": False, "retries": 0},
    "behavior": {"minDelayMs": 0, "maxDelayMs": 0, "pageDelayMs": 0, "requestsPerMinute": 100},
}


def _install_fake_fetch(client: TestClient) -> None:
    service = client.app.state.container.custom_scraper

    async def fake_fetch(url: str, **kwargs: Any) -> Any:
        if "ajax/magnets" in url:
            if "gid=&" in url or url.endswith("gid="):
                text = "<table></table>"
            else:
                text = AJAX_MAGNET_HTML
        elif "/detail/" in url:
            text = DETAIL_WITH_MAGNET if "AAA-001" in url else DETAIL_WITHOUT_MAGNET
        elif "/list" in url:
            text = LIST_HTML
        else:
            raise AssertionError(f"unexpected url: {url}")
        if kwargs.get("with_meta"):
            return text, 200, "text/html; charset=utf-8", url
        return text

    service._fetch_text = fake_fetch  # type: ignore[method-assign]

    movies = client.app.state.container.movies

    async def fake_fetch_bytes(url: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"\xff\xd8\xff\xe0fake-jpeg", "image/jpeg"

    movies.network.fetch_bytes = fake_fetch_bytes  # type: ignore[method-assign]


def test_custom_source_crud(test_client: TestClient) -> None:
    headers = _login_headers(test_client)

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "测试采集源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201
    source = created.json()
    assert source["id"].startswith("custom_")
    assert source["enabled"] is True

    listed = test_client.get("/api/custom-sources", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    sources = test_client.get("/api/sources", headers=headers).json()["items"]
    assert any(s["id"] == source["id"] for s in sources)

    updated = test_client.put(
        f"/api/custom-sources/{source['id']}",
        json={"name": "改名后的采集源", "enabled": False},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "改名后的采集源"
    assert updated.json()["enabled"] is False
    # 禁用后的采集源不应再出现在客户端采集源列表中
    sources = test_client.get("/api/sources", headers=headers).json()["items"]
    assert all(s["id"] != source["id"] for s in sources)

    deleted = test_client.delete(f"/api/custom-sources/{source['id']}", headers=headers)
    assert deleted.status_code == 200
    assert test_client.get("/api/custom-sources", headers=headers).json()["items"] == []


def test_custom_source_test_endpoints(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    list_test = test_client.post(
        "/api/custom-sources/test-list",
        json={"definition": DEFINITION, "page": 1},
        headers=headers,
    )
    assert list_test.status_code == 200
    body = list_test.json()
    assert body["ok"] is True
    assert body["itemCount"] == 2
    assert body["items"][0]["title"].startswith("AAA-001")

    detail_test = test_client.post(
        "/api/custom-sources/test-detail",
        json={
            "definition": DEFINITION,
            "detailUrl": "http://mock.local/detail/AAA-001",
            "listItem": body["items"][0],
        },
        headers=headers,
    )
    assert detail_test.status_code == 200
    detail_body = detail_test.json()
    assert detail_body["ok"] is True
    assert detail_body["fields"]["actors"] == ["演员甲", "演员乙"]
    assert len(detail_body["magnets"]) == 2
    assert detail_body["magnets"][0]["sizeBytes"] > 0


def test_magnet_request_returns_raw_response_and_variables(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    resp = test_client.post(
        "/api/custom-sources/test-magnet",
        json={
            "definition": DEFINITION,
            "detailUrl": "http://mock.local/detail/AAA-001",
            "listItem": {"code": "AAA-001", "title": "AAA-001 标题一"},
        },
        headers=headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["statusCode"] == 200
    assert body["magnetCount"] == 2
    assert "magnet:?xt=urn:btih:" in body["raw"]
    assert body["rawTruncated"] is False
    assert body["variables"]["gid"] == "12561856971"
    assert body["variables"]["uc"] == "1"
    assert body["sentUrl"].startswith("http://mock.local/ajax/magnets?gid=12561856971")
    assert "floor=" in body["sentUrl"]


def test_magnet_base64_in_onclick(test_client: TestClient) -> None:
    """部分站点把磁力 base64 后放进 onclick，需要正则截取 + 解码。"""
    service = test_client.app.state.container.custom_scraper
    html = (
        '<table><tr><td><button class="SkuButton" '
        "onclick=\"copyToClipboard('bWFnbmV0Oj94dD11cm46YnRpaDo1RjhFOEU0QkY1MEQxNUVG"
        "NDg2MUY4MzQ0RTJCMDAwQjI3NDFBRkVGJmFtcDtkbj1bamF2bGlzdC5tZV0=')\">"
        "复制</button></td></tr></table>"
    )
    cfg = MagnetConfig(
        mode="html",
        magnetSelector="button.SkuButton",
        magnetAttr="onclick",
        magnetRegex=r"copyToClipboard\('([^']+)'\)",
        magnetDecode="base64",
    )
    magnets = service.parse_magnet_html(html, cfg, "http://mock.local/detail/1")
    assert len(magnets) == 1
    uri = magnets[0]["uri"]
    assert uri.startswith("magnet:?xt=urn:btih:5F8E8E4BF50D15EF4861F8344E2B000B2741AFEF")
    assert "&amp;" not in uri


def test_magnet_multiple_rules_merge(test_client: TestClient) -> None:
    """同一个页面同时存在明文磁力与 base64 磁力时，多条规则应合并去重。"""
    service = test_client.app.state.container.custom_scraper
    html = (
        "<table><tr><td>"
        '<a href="magnet:?xt=urn:btih:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA">明文磁力</a>'
        '<button class="SkuButton" '
        "onclick=\"copyToClipboard('bWFnbmV0Oj94dD11cm46YnRpaDo1RjhFOEU0QkY1MEQxNUVG"
        "NDg2MUY4MzQ0RTJCMDAwQjI3NDFBRkVGJmFtcDtkbj1bamF2bGlzdC5tZV0=')\">"
        "复制</button>"
        "</td></tr></table>"
    )
    cfg = MagnetConfig(
        mode="html",
        itemSelector="tr",
        magnetSelector="a[href^='magnet:']",
        rules=[
            MagnetRule(
                selector="button.SkuButton",
                attr="onclick",
                regex=r"copyToClipboard\('([^']+)'\)",
                decode="base64",
            )
        ],
    )
    magnets = service.parse_magnet_html(html, cfg, "http://mock.local/detail/1")
    uris = [m["uri"] for m in magnets]
    assert len(uris) == 2
    assert any("AAAA" in uri for uri in uris)
    assert any("5F8E8E4B" in uri for uri in uris)


def test_cover_octet_stream_normalized(test_client: TestClient) -> None:
    """图床返回 application/octet-stream 时，应按字节特征识别为图片。"""
    storage = test_client.app.state.container.storage
    rel = storage.save_cover_bytes(
        source_id="custom_test",
        external_id="ABC-001",
        data=b"\xff\xd8\xff\xe0fake-jpeg",
        content_type="application/octet-stream",
        cover_url="https://img.local/cover/no-ext",
    )
    assert rel.endswith(".jpg")
    data, ctype = storage.read_cover(rel)
    assert data.startswith(b"\xff\xd8\xff")
    assert ctype == "image/jpeg"


def test_cleanup_rules_strip_injected_ads(test_client: TestClient) -> None:
    """站点植入的广告前后缀应被清洗掉，URL 字段不受影响。"""
    service = test_client.app.state.container.custom_scraper
    rules = [
        TextReplaceRule(pattern="MyAv番号查询--", replacement="", regex=False),
        TextReplaceRule(pattern=r"\s*\[广告\]$", replacement="", regex=True),
    ]
    item = {
        "title": "MyAv番号查询--Favorite Sin 2 [广告]",
        "studio": "MyAv番号查询--Studio",
        "coverUrl": "https://img.local/MyAv番号查询--.jpg",
        "actors": ["MyAv番号查询--演员甲"],
    }
    cleaned = service._apply_cleanup(item, rules)
    assert cleaned["title"] == "Favorite Sin 2"
    assert cleaned["studio"] == "Studio"
    assert cleaned["coverUrl"] == "https://img.local/MyAv番号查询--.jpg"
    assert cleaned["actors"] == ["演员甲"]


def test_custom_source_scrape_requires_magnet_and_marks_new(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "测试采集源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201
    source_id = created.json()["id"]

    sources = test_client.get("/api/sources", headers=headers).json()["items"]
    assert any(s["id"] == source_id for s in sources)

    run = test_client.post(
        "/api/scrape/run",
        json={
            "sourceId": source_id,
            "action": "list",
            "page": 1,
            "pages": 1,
            "skipExisting": True,
            "fetchDetails": True,
        },
        headers=headers,
    )
    assert run.status_code == 200
    body = run.json()
    # BBB-002 没有磁力链接，必须不入库
    assert body["savedCount"] == 1
    assert body["noMagnetSkipped"] == 1
    assert body["listItemCount"] == 2
    assert body["message"].startswith("共解析 2 条")
    assert any("BBB-002" in line and "未解析到磁力" in line for line in body["logs"])

    movies = test_client.get(f"/api/movies?sourceId={source_id}", headers=headers).json()
    assert movies["total"] == 1
    movie = movies["items"][0]
    assert movie["code"] == "AAA-001"
    assert movie["hasMagnet"] is True
    assert movie["magnetCount"] == 2
    assert movie["actors"] == ["演员甲", "演员乙"]
    assert movie["isNew"] is True

    detail = test_client.get(f"/api/movies/{movie['id']}", headers=headers).json()
    assert detail["createdAt"] == movie["createdAt"]
    assert detail["imageCount"] == 2
    first_image = test_client.get(f"/api/movies/{movie['id']}/images/0", headers=headers)
    assert first_image.status_code == 200
    assert first_image.content.startswith(b"\xff\xd8")
    assert first_image.headers["content-type"].startswith("image/jpeg")

    deleted = test_client.delete(f"/api/movies/{movie['id']}", headers=headers)
    assert deleted.status_code == 200
    assert test_client.get(f"/api/movies/{movie['id']}", headers=headers).status_code == 404
    assert test_client.get(f"/api/movies/{movie['id']}/images/0", headers=headers).status_code == 404
    listing = test_client.get("/api/movies", headers=headers).json()
    assert listing["total"] == 0


def test_scrape_requires_cover_before_saving(test_client: TestClient) -> None:
    """列表和详情都没有封面地址时不入库，并进入失败队列等待修正规则后重试。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)
    definition = copy.deepcopy(DEFINITION)
    definition["list"]["fields"].pop("coverUrl", None)
    definition["detail"]["fields"]["coverUrl"] = {"selector": ".missing", "attr": "src"}
    created = test_client.post(
        "/api/custom-sources",
        json={"name": "无封面源", "enabled": True, "definition": definition},
        headers=headers,
    )
    source_id = created.json()["id"]
    run = test_client.post(
        "/api/scrape/run",
        json={
            "sourceId": source_id,
            "action": "list",
            "page": 1,
            "pages": 1,
            "fetchDetails": True,
        },
        headers=headers,
    )
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["savedCount"] == 0
    assert body["detailFailedCount"] == 2
    assert any("未采集到电影封面" in line for line in body["logs"])
    assert test_client.get("/api/movies", headers=headers).json()["total"] == 0
    failures = test_client.get(
        f"/api/custom-sources/{source_id}/failures", headers=headers
    ).json()
    assert failures["unresolvedCount"] == 2


def test_clear_custom_source_movies(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "待清空源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    source_id = created.json()["id"]

    payload = {
        "sourceId": source_id,
        "action": "list",
        "page": 1,
        "pages": 1,
        "skipExisting": True,
        "fetchDetails": True,
    }
    run = test_client.post("/api/scrape/run", json=payload, headers=headers)
    assert run.status_code == 200
    query = f"/api/movies?sourceId={source_id}"
    assert test_client.get(query, headers=headers).json()["total"] == 1

    cleared = test_client.delete(f"/api/custom-sources/{source_id}/movies", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["deleted"] == 1
    assert test_client.get(query, headers=headers).json()["total"] == 0

    # “清空数据”是彻底物理清理（含墓碑），重新采集可以正常入库
    again = test_client.post("/api/scrape/run", json=payload, headers=headers)
    assert again.status_code == 200
    assert again.json()["savedCount"] == 1
    assert test_client.get(query, headers=headers).json()["total"] == 1


def test_clear_custom_source_movies_by_created_at(test_client: TestClient) -> None:
    """按入库时间段清空，只删除范围内影片及对应墓碑。"""
    headers = _login_headers(test_client)
    created = test_client.post(
        "/api/custom-sources",
        json={"name": "按时间清理", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    source_id = created.json()["id"]
    db = test_client.app.state.container.db
    with db.session() as conn:
        for ext, day in (("old", "09"), ("target", "11"), ("new", "12")):
            stamp = f"2026-12-{day}T08:00:00+00:00"
            conn.execute(
                "INSERT INTO movies (source_id, external_id, title, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (source_id, ext, f"影片 {ext}", stamp, stamp),
            )
            conn.execute(
                "INSERT INTO deleted_movies (source_id, external_id, title, deleted_at) "
                "VALUES (?, ?, ?, ?)",
                (source_id, ext, f"影片 {ext}", stamp),
            )

    cleared = test_client.delete(
        f"/api/custom-sources/{source_id}/movies",
        params={
            "createdFrom": "2026-12-10T00:00:00+00:00",
            "createdTo": "2026-12-12T00:00:00+00:00",
        },
        headers=headers,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["deleted"] == 1
    movies = test_client.get(
        f"/api/movies?sourceId={source_id}&size=100", headers=headers
    ).json()
    assert {item["externalId"] for item in movies["items"]} == {"old", "new"}
    with db.session() as conn:
        tombstones = conn.execute(
            "SELECT external_id FROM deleted_movies WHERE source_id = ?", (source_id,)
        ).fetchall()
    assert {row["external_id"] for row in tombstones} == {"old", "new"}


def test_delete_custom_source_removes_collected_movies(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "待删除源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    source_id = created.json()["id"]
    payload = {
        "sourceId": source_id,
        "action": "list",
        "page": 1,
        "pages": 1,
        "skipExisting": True,
        "fetchDetails": True,
    }
    assert test_client.post("/api/scrape/run", json=payload, headers=headers).status_code == 200
    query = f"/api/movies?sourceId={source_id}"
    assert test_client.get(query, headers=headers).json()["total"] == 1

    deleted = test_client.delete(f"/api/custom-sources/{source_id}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["deletedMovies"] == 1
    # 采集源删除后，它采集的影片也必须一起物理删除
    assert test_client.get(query, headers=headers).json()["total"] == 0
    assert test_client.get("/api/movies", headers=headers).json()["total"] == 0


def test_list_url_page_placeholder_and_query_param() -> None:
    """列表地址：{page} 占位符和 ?page=1 查询参数都要能正确翻页（第一页从 1 开始）。"""
    assert apply_page_to_url("https://a.example/list/page/{page}", 1) == (
        "https://a.example/list/page/1"
    )
    assert apply_page_to_url("https://a.example/list/page/{page}", 3) == (
        "https://a.example/list/page/3"
    )
    first = "https://javquery.cc/fc2.html?Ttype=1&other=abc&page=1&sort=DESC&tag=all"
    assert apply_page_to_url(first, 1) == first
    assert "page=2" in apply_page_to_url(first, 2)
    # 其它参数原样保留，不会被重排或重新编码
    assert "other=abc" in apply_page_to_url(first, 2)
    assert "tag=all" in apply_page_to_url(first, 2)
    # 完全不含页码的地址保持原样
    assert apply_page_to_url("https://a.example/list", 2) == "https://a.example/list"


def test_build_list_url_uses_first_page_then_query_param(test_client: TestClient) -> None:
    service = test_client.app.state.container.custom_scraper
    definition = CustomSourceDefinition.model_validate(
        {
            "baseUrl": "https://javquery.cc",
            "list": {
                "urlTemplate": "https://javquery.cc/fc2.html?page=1&sort=DESC",
                "itemSelector": "div.col",
            },
        }
    )
    assert service.build_list_url(definition, 1) == "https://javquery.cc/fc2.html?page=1&sort=DESC"
    assert service.build_list_url(definition, 2) == "https://javquery.cc/fc2.html?page=2&sort=DESC"


def test_srcset_and_lazy_image_pick_best_url() -> None:
    assert (
        _pick_largest_srcset("t.jpg 320w, m.jpg 640w, l.jpg 1280w")
        == "l.jpg"
    )
    assert _pick_largest_srcset("small.jpg 1x, large.jpg 2x") == "large.jpg"

    lazy = BeautifulSoup('<img src="/thumb.jpg" data-src="/full.jpg">', "html.parser").img
    assert _best_image_src(lazy) == "/full.jpg"

    srcset = BeautifulSoup(
        '<img src="/default.jpg" srcset="/a.jpg 480w, /b.jpg 1600w">', "html.parser"
    ).img
    assert _best_image_src(srcset) == "/b.jpg"


def test_inline_base64_html_script_is_decoded() -> None:
    inner = '<div class="post grid"><a href="/detail/AAA-001">AAA-001 标题</a></div>'
    encoded = base64.b64encode(inner.encode("utf-8")).decode("ascii")
    shell = (
        '<div id="Grid_id"><script>'
        f'var c = decodeURIComponent(escape(atob("{encoded}")));'
        'document.getElementById("Grid_id").innerHTML = c;'
        "</script></div>"
    )

    merged = _inline_decoded_html(shell)
    assert 'class="post grid"' in merged
    assert "AAA-001 标题" in merged


def test_inline_decoded_html_keeps_plain_html() -> None:
    html = "<html><body><div class='item'>plain</div></body></html>"
    assert _inline_decoded_html(html) == html


def test_extract_image_from_onmouseover_attribute() -> None:
    html = (
        '<div class="item">'
        '<img src="http://pic.javbooks.com/uncen/s/2026/12/115987_HEYZO-3999.jpg" '
        "onmouseover=\"showtrail('http://pic.javbooks.com/uncen/b/2026/12/115987_HEYZO-3999.jpg','',10,10)\">"
        "</div>"
    )
    node = BeautifulSoup(html, "html.parser").div
    value = extract_value(
        node,
        {
            "selector": "img",
            "attr": "onmouseover",
            "regex": r"showtrail\(\s*['\"]([^'\"]+)['\"]",
        },
        "http://pic.javbooks.com",
    )
    assert value == "http://pic.javbooks.com/uncen/b/2026/12/115987_HEYZO-3999.jpg"


def test_encoded_list_html_can_be_parsed(test_client: TestClient) -> None:
    service = test_client.app.state.container.custom_scraper
    definition = CustomSourceDefinition(**DEFINITION)
    encoded = base64.b64encode(LIST_HTML.encode("utf-8")).decode("ascii")
    shell = (
        '<div id="Grid_id"><script>'
        f'var c = decodeURIComponent(escape(atob("{encoded}")));'
        'document.getElementById("Grid_id").innerHTML = c;'
        "</script></div>"
    )

    items, _ = service.parse_list_page(
        _inline_decoded_html(shell),
        "http://mock.local/list",
        definition,
    )
    assert len(items) == 2
    assert items[0]["title"].startswith("AAA-001")


def test_list_cover_used_when_detail_cover_missing(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    definition = copy.deepcopy(DEFINITION)
    definition["detail"]["fields"]["coverUrl"] = {"selector": ".not-found", "attr": "src"}

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "封面回退测试", "enabled": True, "definition": definition},
        headers=headers,
    )
    source_id = created.json()["id"]
    run = test_client.post(
        "/api/scrape/run",
        json={"sourceId": source_id, "action": "list", "page": 1, "pages": 1, "fetchDetails": True},
        headers=headers,
    )
    assert run.status_code == 200

    movies = test_client.get(f"/api/movies?sourceId={source_id}", headers=headers).json()
    assert movies["total"] == 1
    assert movies["items"][0]["coverUrl"] == "http://mock.local/covers/aaa.jpg"


def test_magnet_json_api_paths(test_client: TestClient) -> None:
    service = test_client.app.state.container.custom_scraper
    cfg = MagnetConfig(
        mode="json",
        itemsPath="data.list",
        magnetPath="magnet",
        namePath="name",
        sizePath="size",
        sizeBytesPath="bytes",
    )
    magnets = service.parse_magnet_json(
        {
            "data": {
                "list": [
                    {
                        "magnet": "magnet:?xt=urn:btih:0123456789abcdef0123456789abcdef01234567",
                        "name": "API 磁力",
                        "size": "1.5GB",
                        "bytes": 1610612736,
                    },
                    {"magnet": "not-a-magnet", "name": "无效"},
                ]
            }
        },
        cfg,
    )
    assert len(magnets) == 1
    assert magnets[0]["name"] == "API 磁力"
    assert magnets[0]["sizeBytes"] == 1610612736


def test_custom_source_definition_accepts_api_magnet_vars() -> None:
    definition = CustomSourceDefinition.model_validate(DEFINITION)
    assert definition.detail.magnets.mode == "ajax-html"
    assert definition.detail.magnets.vars[0].source == "detail-html"


def test_render_engine_order_falls_back(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = test_client.app.state.container.custom_scraper
    monkeypatch.setattr(
        "server.app.services.custom_scraper_service.playwright_available", lambda: False
    )

    auto = CustomNetworkConfig(useFlareSolverr=True, renderEngine="auto")
    assert service._render_engine_order(auto, "http://solver:8191/v1") == [
        "flaresolverr",
        "playwright",
    ]
    # 未配置求解地址时不应把 FlareSolverr 放进候选
    assert service._render_engine_order(auto, "") == ["playwright"]

    assert service._render_engine_order(
        CustomNetworkConfig(renderEngine="playwright"), ""
    ) == ["playwright"]
    assert service._render_engine_order(
        CustomNetworkConfig(renderEngine="flaresolverr"), "http://solver:8191/v1"
    ) == ["flaresolverr"]


def test_force_render_without_engine_reports_hint(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = test_client.app.state.container.custom_scraper
    monkeypatch.setattr(
        "server.app.services.custom_scraper_service.playwright_available", lambda: False
    )
    monkeypatch.setattr(service.network, "get_raw_settings", lambda: {})
    definition = CustomSourceDefinition.model_validate(
        {
            **DEFINITION,
            "network": {
                "useProxy": False,
                "useFlareSolverr": False,
                "forceRender": True,
                "renderEngine": "auto",
            },
        }
    )

    with pytest.raises(RuntimeError) as excinfo:
        asyncio.run(
            service._fetch_text(
                "http://mock.local/list",
                source_key="custom_render_test",
                definition=definition,
            )
        )
    assert "Playwright" in str(excinfo.value)
    assert definition.list.fields["detailUrl"].attr == "href"


def test_scrape_progress_snapshot_reports_state(test_client: TestClient) -> None:
    """采集进度：没跑过时是 idle，跑完之后能看到最后一次的统计。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    idle = test_client.get("/api/scrape/progress", headers=headers)
    assert idle.status_code == 200
    assert idle.json()["running"] is False
    assert idle.json()["status"] == "idle"

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "进度源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    source_id = created.json()["id"]
    run = test_client.post(
        "/api/scrape/run",
        json={
            "sourceId": source_id,
            "action": "list",
            "page": 1,
            "pages": 1,
            "skipExisting": True,
            "fetchDetails": True,
        },
        headers=headers,
    )
    assert run.status_code == 200

    progress = test_client.get("/api/scrape/progress", headers=headers).json()
    assert progress["running"] is False
    assert progress["status"] == "ok"
    assert progress["sourceId"] == source_id
    assert progress["page"] == 1
    assert progress["totalPages"] == 1
    assert progress["totalItems"] == 2
    assert progress["processed"] == 2
    assert progress["savedCount"] == 1
    assert progress["startedAt"]
    assert progress["finishedAt"]


def test_scrape_failures_are_queued_and_can_be_retried(test_client: TestClient) -> None:
    """失败条目：详情抓取失败会进失败队列，修好之后可以只重试失败条目。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    service = test_client.app.state.container.custom_scraper
    movies = test_client.app.state.container.movies
    original_fetch = service._fetch_text
    state = {"fail_detail": True}

    async def flaky_fetch(url: str, **kwargs: Any) -> Any:
        if state["fail_detail"] and "/detail/AAA-001" in url:
            raise RuntimeError("模拟详情页 502")
        return await original_fetch(url, **kwargs)

    service._fetch_text = flaky_fetch  # type: ignore[method-assign]

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "失败队列源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    source_id = created.json()["id"]
    payload = {
        "sourceId": source_id,
        "action": "list",
        "page": 1,
        "pages": 1,
        "skipExisting": True,
        "fetchDetails": True,
    }
    run = test_client.post("/api/scrape/run", json=payload, headers=headers)
    assert run.status_code == 200
    assert run.json()["detailFailedCount"] == 1
    assert run.json()["savedCount"] == 0

    failures = test_client.get(
        f"/api/custom-sources/{source_id}/failures", headers=headers
    ).json()
    assert failures["unresolvedCount"] == 1
    assert failures["items"][0]["externalId"] == "AAA-001"
    assert "详情抓取失败" in failures["items"][0]["error"]

    # 站点恢复后只重试失败条目
    state["fail_detail"] = False
    retried = test_client.post(
        f"/api/custom-sources/{source_id}/failures/retry", headers=headers
    )
    assert retried.status_code == 200
    retry_body = retried.json()
    assert retry_body["attempted"] == 1
    assert retry_body["savedCount"] == 1
    assert retry_body["failedCount"] == 0
    assert retry_body["resolvedCount"] == 1
    assert test_client.get("/api/movies?sourceId=%s" % source_id, headers=headers).json()[
        "total"
    ] == 1

    after = test_client.get(f"/api/custom-sources/{source_id}/failures", headers=headers).json()
    assert after["unresolvedCount"] == 0
    assert after["items"] == []

    # 补偿重试同样会写一条采集日志，方便回溯
    logs = test_client.get(f"/api/custom-sources/{source_id}/logs", headers=headers).json()
    assert any(log["message"].startswith("[失败重试]") for log in logs["items"])

    # 队列为空时再点重试不应该报错
    empty = test_client.post(f"/api/custom-sources/{source_id}/failures/retry", headers=headers)
    assert empty.status_code == 200
    assert empty.json()["attempted"] == 0


def test_lint_definition_reports_actionable_issues(test_client: TestClient) -> None:
    """规则自检：空选择器/分页缺 page/详情模板缺占位符都要给出提示。"""
    headers = _login_headers(test_client)

    bad = test_client.post(
        "/api/custom-sources/lint",
        json={"definition": {"baseUrl": "", "list": {"maxPages": 3}}},
        headers=headers,
    )
    assert bad.status_code == 200, bad.text
    body = bad.json()
    assert body["ok"] is False
    fields = {item["field"] for item in body["items"]}
    assert "list.itemSelector" in fields
    assert "list.urlTemplate" in fields

    good = test_client.post(
        "/api/custom-sources/lint",
        json={"definition": DEFINITION},
        headers=headers,
    )
    assert good.status_code == 200
    issues = good.json()["items"]
    # 分页模板带 {page}，不该再提示分页问题
    assert all("page 参数" not in item["message"] for item in issues)


GALLERY_DETAIL_HTML = """
<html><body>
  <h1>CCC-003 标题三</h1>
  <p class="code">識別碼: CCC-003</p>
  <a class="btn-gallery" href="javascript:;">查看剧照</a>
  <script>var gid = 7788;</script>
</body></html>
"""


def _gallery_definition(
    gallery: dict[str, Any],
    gallery_rule: dict[str, Any] | None = None,
    clicks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "title": {"selector": "h1", "attr": "text"},
        "code": {"selector": "p.code", "attr": "text"},
    }
    # 剧照的 CSS 选择器/属性统一放在 detail.fields["galleryUrls"]
    if gallery_rule:
        fields["galleryUrls"] = gallery_rule
    return {
        "baseUrl": "http://mock.local",
        "detail": {
            "enabled": True,
            # 渲染后点击是详情页级配置，与剧照无关
            "clicks": clicks or [],
            "fields": fields,
            "magnets": {"mode": "html", "magnetSelector": "a[href^='magnet:']"},
            "gallery": gallery,
        },
    }


def _install_gallery_fetch(client: TestClient, detail_html: str, gallery_html: str) -> list[str]:
    """装一个假 fetch：详情页返回 detail_html，剧照接口返回 gallery_html。"""
    service = client.app.state.container.custom_scraper
    calls: list[str] = []

    async def fake_fetch(url: str, **kwargs: Any) -> Any:
        calls.append(url)
        if "/ajax/gallery" in url:
            return gallery_html
        if "detail" in url:
            return detail_html
        raise AssertionError(f"unexpected url: {url}")

    service._fetch_text = fake_fetch  # type: ignore[method-assign]
    return calls


def test_gallery_from_ajax_endpoint_when_button_clicked(test_client: TestClient) -> None:
    """剧照接口：详情页只有一个“查看剧照”按钮时，仍能从接口解析出剧照。"""
    headers = _login_headers(test_client)
    calls = _install_gallery_fetch(
        test_client,
        GALLERY_DETAIL_HTML,
        """
        <div class="photos">
          <a class="photo" href="/photos/g1.jpg"></a>
          <a class="photo" href="/photos/g2.jpg"></a>
          <a class="photo" href="/photos/g3.jpg"></a>
        </div>
        """,
    )
    definition = _gallery_definition(
        {
            "mode": "ajax-html",
            "request": {
                "urlTemplate": "http://mock.local/ajax/gallery?gid={gid}",
                "method": "GET",
            },
            "vars": [{"name": "gid", "source": "detail-html", "regex": "gid\\s*=\\s*(\\d+)"}],
        },
        {"selector": "a.photo", "attr": "href", "multiple": True},
    )

    resp = test_client.post(
        "/api/custom-sources/test-detail",
        json={"definition": definition, "detailUrl": "http://mock.local/detail/CCC-003"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["fields"]["galleryUrls"] == [
        "http://mock.local/photos/g1.jpg",
        "http://mock.local/photos/g2.jpg",
        "http://mock.local/photos/g3.jpg",
    ]
    assert "3 张剧照" in body["message"]
    # 请求接口时参数已按 vars 从详情页 HTML 提取
    assert any("/ajax/gallery?gid=7788" in url for url in calls)


def test_gallery_script_regex_fallback(test_client: TestClient) -> None:
    """script 兜底：图片数组写在 <script> 里也能抓到，不必真的点击。"""
    headers = _login_headers(test_client)
    html = """
    <html><body>
      <h1>DDD-004 标题四</h1>
      <script>
        var photos = ["/p/1.jpg", "/p/2.jpg", "/p/2.jpg"];
      </script>
    </body></html>
    """
    _install_gallery_fetch(test_client, html, "<div></div>")
    definition = _gallery_definition({"mode": "auto"})

    resp = test_client.post(
        "/api/custom-sources/test-detail",
        json={"definition": definition, "detailUrl": "http://mock.local/detail/DDD-004"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 去重后 2 张，相对路径补成绝对地址
    assert body["fields"]["galleryUrls"] == [
        "http://mock.local/p/1.jpg",
        "http://mock.local/p/2.jpg",
    ]
    assert "2 张剧照" in body["message"]


CLICKED_DETAIL_HTML = """
<html><body>
  <h1>EEE-005 标题五</h1>
  <a class="btn-gallery" href="javascript:;">查看剧照</a>
  <!-- 这段只有点击按钮后才会被 JS 插入，渲染后取 DOM 才能拿到 -->
  <div id="sample-waterfall">
    <a class="sample-box" href="/shots/1.jpg"></a>
    <a class="sample-box" href="/shots/2.jpg"></a>
  </div>
</body></html>
"""


def test_gallery_render_click_selector(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """渲染后自动点击：详情页级规则按顺序传给渲染器，再用最终 DOM 跑字段。"""
    from server.app.services.browser_renderer import RenderedPage

    captured: dict[str, Any] = {}

    async def fake_render(url: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return RenderedPage(html=CLICKED_DETAIL_HTML, cookies={}, user_agent="test-ua")

    monkeypatch.setattr(
        "server.app.services.custom_scraper_service.render_with_playwright", fake_render
    )
    monkeypatch.setattr(
        "server.app.services.custom_scraper_service.playwright_available", lambda: True
    )

    headers = _login_headers(test_client)
    definition = _gallery_definition(
        {"mode": "html"},
        {"selector": "#sample-waterfall a.sample-box", "attr": "href", "multiple": True},
        # 多条点击规则：先点开剧照，再切到「全部」标签，全部执行完才取 DOM
        clicks=[
            {"selector": "a.btn-gallery", "waitMs": 900, "sleepMs": 300},
            {"selector": "a.tab-all", "waitMs": 500, "sleepMs": 0},
        ],
    )
    resp = test_client.post(
        "/api/custom-sources/test-detail",
        json={"definition": definition, "detailUrl": "http://mock.local/detail/EEE-005"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 点击规则按配置顺序、连同等待/休眠一起传给渲染器
    assert captured["click_steps"] == [
        {"selector": "a.btn-gallery", "waitMs": 900, "sleepMs": 300},
        {"selector": "a.tab-all", "waitMs": 500, "sleepMs": 0},
    ]
    # 点击后插入的剧照被解析出来
    assert body["fields"]["galleryUrls"] == [
        "http://mock.local/shots/1.jpg",
        "http://mock.local/shots/2.jpg",
    ]
    # 最终 DOM 一并返回，前台直接渲染对照
    assert "sample-waterfall" in body["html"]


def test_detail_js_preprocess_passed_to_renderer(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """JS 预处理：脚本作为 page_script 交给渲染器，执行完的 DOM 再跑字段规则。"""
    from server.app.services.browser_renderer import RenderedPage

    captured: dict[str, Any] = {}

    async def fake_render(url: str, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return RenderedPage(html=CLICKED_DETAIL_HTML, cookies={}, user_agent="test-ua")

    monkeypatch.setattr(
        "server.app.services.custom_scraper_service.render_with_playwright", fake_render
    )
    monkeypatch.setattr(
        "server.app.services.custom_scraper_service.playwright_available", lambda: True
    )

    headers = _login_headers(test_client)
    definition = _gallery_definition(
        {"mode": "html"},
        {"selector": "#sample-waterfall a.sample-box", "attr": "href", "multiple": True},
    )
    script = "document.querySelectorAll('.ad').forEach((el) => el.remove());"
    definition["detail"]["script"] = script
    resp = test_client.post(
        "/api/custom-sources/test-detail",
        json={"definition": definition, "detailUrl": "http://mock.local/detail/EEE-005"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # 脚本原样传给渲染器（在浏览器里执行完才取最终 DOM）
    assert captured["page_script"] == script
    # DOM 处理后的剧照照常被解析出来
    assert body["fields"]["galleryUrls"] == [
        "http://mock.local/shots/1.jpg",
        "http://mock.local/shots/2.jpg",
    ]


def test_lint_warns_js_preprocess_needs_playwright(test_client: TestClient) -> None:
    """JS 预处理依赖 Playwright：引擎被锁成 FlareSolverr 时静态检查要提示。"""
    service = test_client.app.state.container.custom_scraper
    definition = CustomSourceDefinition.model_validate(
        {
            **DEFINITION,
            "detail": {**DEFINITION["detail"], "script": "document.title = 'x';"},
            "network": {
                "useProxy": False,
                "useFlareSolverr": True,
                "renderEngine": "flaresolverr",
            },
        }
    )
    issues = service.lint_definition(definition)
    script_issues = [i for i in issues if i.field == "detail.script"]
    assert script_issues, [i.message for i in issues]
    assert any("FlareSolverr" in i.message for i in script_issues)


def test_js_preprocess_null_click_error_is_actionable() -> None:
    """querySelector 返回 null 后 click 的浏览器异常要定位到用户脚本行。"""
    from server.app.services.browser_renderer import format_page_script_error

    exc = Exception(
        "Page.evaluate: TypeError: Cannot read properties of null (reading 'click') "
        "at eval (eval at evaluate (:377:30), <anonymous>:2:54)"
    )
    message = format_page_script_error(exc)
    assert "脚本第 1 行" in message
    assert "?.click()" in message
    assert "渲染后自动点击" in message


def test_lint_warns_unsafe_js_click(test_client: TestClient) -> None:
    service = test_client.app.state.container.custom_scraper
    definition = CustomSourceDefinition.model_validate(
        {
            **DEFINITION,
            "detail": {
                **DEFINITION["detail"],
                "script": "document.querySelector('.show-more').click();",
            },
        }
    )
    issues = service.lint_definition(definition)
    assert any(i.field == "detail.script" and "?." in i.message for i in issues)


def test_site_cookie_manager_crud_and_domain_matching(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    created = test_client.post(
        "/api/cookies",
        json={
            "name": "主站",
            "domain": "https://www.mock.local/path",
            "cookie": "session=abc; theme=dark",
            "enabled": True,
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["domain"] == "mock.local"

    service = test_client.app.state.container.site_cookies
    assert service.cookies_for_url("https://sub.mock.local/list") == {
        "session": "abc",
        "theme": "dark",
    }
    assert service.cookies_for_url("https://other.local/") == {}

    specific = test_client.post(
        "/api/cookies",
        json={"domain": "sub.mock.local", "cookie": "session=specific", "enabled": True},
        headers=headers,
    )
    assert specific.status_code == 201
    # 多条都匹配时使用域名更精确的一条
    assert service.cookies_for_url("https://sub.mock.local/") == {"session": "specific"}

    disabled = test_client.put(
        f"/api/cookies/{item['id']}",
        json={"name": "主站", "domain": "mock.local", "cookie": "session=abc", "enabled": False},
        headers=headers,
    )
    assert disabled.status_code == 200
    assert service.cookies_for_url("https://mock.local/") == {}
    assert test_client.delete(f"/api/cookies/{item['id']}", headers=headers).status_code == 200
    assert test_client.delete(
        f"/api/cookies/{specific.json()['id']}", headers=headers
    ).status_code == 200


def test_scraper_uses_cookie_manager_and_rule_override(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = _login_headers(test_client)
    created = test_client.post(
        "/api/cookies",
        json={"domain": "mock.local", "cookie": "session=manager; managerOnly=yes"},
        headers=headers,
    )
    assert created.status_code == 201
    service = test_client.app.state.container.custom_scraper
    definition = CustomSourceDefinition.model_validate(
        {
            **DEFINITION,
            "network": {"retries": 0, "cookie": "session=rule"},
            "behavior": {"minDelayMs": 0, "maxDelayMs": 0},
        }
    )
    captured: dict[str, Any] = {}

    class FakeResponse:
        status_code = 200
        text = "ok"
        headers: dict[str, str] = {}
        url = "https://www.mock.local/list"

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def request(self, *args: Any, **kwargs: Any) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr("server.app.services.custom_scraper_service.httpx.AsyncClient", FakeClient)
    text = asyncio.run(
        service._fetch_text(
            "https://www.mock.local/list",
            source_key="custom_cookie",
            definition=definition,
        )
    )
    assert text == "ok"
    assert captured["cookies"] == {"session": "rule", "managerOnly": "yes"}


def test_interrupted_running_scrapes_are_closed_and_restarted(test_client: TestClient) -> None:
    """容器重启：旧 running 日志标记中断，仍启用的源按批量分组规则自动重跑。"""
    headers = _login_headers(test_client)
    enabled = test_client.post(
        "/api/custom-sources",
        json={"name": "待恢复源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    ).json()
    disabled = test_client.post(
        "/api/custom-sources",
        json={"name": "禁用源", "enabled": False, "definition": DEFINITION},
        headers=headers,
    ).json()
    movies = test_client.app.state.container.movies
    enabled_log = movies._start_scrape_log(enabled["id"], utc_now_iso())
    disabled_log = movies._start_scrape_log(disabled["id"], utc_now_iso())
    assert enabled_log and disabled_log

    captured: dict[str, Any] = {}

    async def fake_batch(source_ids: list[str], **kwargs: Any) -> dict[str, Any]:
        captured["sourceIds"] = source_ids
        captured["kwargs"] = kwargs
        return {"message": "恢复完成"}

    movies.run_scrape_batch = fake_batch  # type: ignore[method-assign]
    result = asyncio.run(movies.recover_interrupted_scrapes())
    assert result["interrupted"] == 2
    assert result["restarted"] == 1
    assert captured["sourceIds"] == [enabled["id"]]
    assert captured["kwargs"] == {"fetch_details": True, "skip_existing": True}

    for source_id in (enabled["id"], disabled["id"]):
        logs = test_client.get(
            f"/api/custom-sources/{source_id}/logs", headers=headers
        ).json()["items"]
        assert len(logs) == 1
        assert logs[0]["status"] == "error"
        assert "容器重启" in logs[0]["message"]
        assert logs[0]["finishedAt"]
        assert any("自动重新采集" in line for line in logs[0]["logs"])


def test_scrape_log_overview_aggregates_rules_and_flags_problems(
    test_client: TestClient,
) -> None:
    """跨规则概览：按规则聚合、按时间过滤、异常规则优先展示。"""
    headers = _login_headers(test_client)
    ok_source = test_client.post(
        "/api/custom-sources",
        json={"name": "正常源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    ).json()["id"]
    bad_source = test_client.post(
        "/api/custom-sources",
        json={"name": "异常源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    ).json()["id"]
    idle_source = test_client.post(
        "/api/custom-sources",
        json={"name": "未跑源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    ).json()["id"]
    disabled_source = test_client.post(
        "/api/custom-sources",
        json={"name": "禁用源", "enabled": False, "definition": DEFINITION},
        headers=headers,
    ).json()["id"]

    movies = test_client.app.state.container.movies
    movies._record_scrape_log(
        ok_source,
        "2026-12-27T02:00:00+00:00",
        status="ok",
        result={"listItemCount": 20, "savedCount": 10, "skippedCount": 8,
                "tombstoneSkipped": 2, "noMagnetSkipped": 0, "detailFailedCount": 0},
    )
    movies._record_scrape_log(
        ok_source,
        "2026-12-27T06:00:00+00:00",
        status="ok",
        result={"listItemCount": 10, "savedCount": 5, "skippedCount": 5,
                "tombstoneSkipped": 0, "noMagnetSkipped": 0, "detailFailedCount": 0},
    )
    movies._record_scrape_log(
        bad_source,
        "2026-12-27T03:00:00+00:00",
        status="error",
        message="详情页超时",
        result={"listItemCount": 30, "savedCount": 0, "skippedCount": 0,
                "tombstoneSkipped": 0, "noMagnetSkipped": 0, "detailFailedCount": 4},
    )
    # 范围外（昨天）的记录不应计入今天
    movies._record_scrape_log(
        bad_source,
        "2026-12-26T03:00:00+00:00",
        status="ok",
        result={"listItemCount": 99, "savedCount": 99, "skippedCount": 0,
                "tombstoneSkipped": 0, "noMagnetSkipped": 0, "detailFailedCount": 0},
    )

    resp = test_client.get(
        "/api/scrape/logs/overview",
        params={
            "since": "2026-12-27T00:00:00+00:00",
            "until": "2026-12-28T00:00:00+00:00",
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    totals = body["totals"]
    assert totals["runCount"] == 3
    assert totals["listItemCount"] == 60
    assert totals["savedCount"] == 15
    assert totals["skippedCount"] == 13
    assert totals["tombstoneSkipped"] == 2
    assert totals["detailFailedCount"] == 4
    assert totals["failedRuns"] == 1

    by_id = {item["sourceId"]: item for item in body["sources"]}
    assert by_id[ok_source]["runCount"] == 2
    assert by_id[ok_source]["hasProblem"] is False
    assert by_id[ok_source]["lastStartedAt"].startswith("2026-12-27T06:00")

    assert by_id[bad_source]["runCount"] == 1
    assert by_id[bad_source]["hasProblem"] is True
    assert "采集失败" in by_id[bad_source]["problemReason"]
    assert "详情/封面失败" in by_id[bad_source]["problemReason"]
    assert by_id[bad_source]["lastMessage"] == "详情页超时"

    # 范围内没跑过的启用规则也要出现，提醒规则可能失效
    assert by_id[idle_source]["runCount"] == 0
    assert by_id[idle_source]["hasProblem"] is True
    assert "没有采集记录" in by_id[idle_source]["problemReason"]
    # 禁用规则不刷存在感
    assert disabled_source not in by_id

    # 异常规则优先，正常规则排最后
    assert body["sources"][0]["sourceId"] == bad_source
    assert body["sources"][-1]["sourceId"] == ok_source

    # 最近采集序列按时间正序，供客户端折线图使用
    assert len(body["recentRuns"]) == 3
    assert [run["sourceName"] for run in body["recentRuns"]] == ["正常源", "异常源", "正常源"]
    assert body["recentRuns"][1]["failedCount"] == 4
    assert body["recentRuns"][2]["savedCount"] == 5


def test_code_normalize_rules_strip_fc2_ppv(test_client: TestClient) -> None:
    """番号归一化规则：先大写再按规则改写，FC2-PPV-5015048 收敛成 FC2-5015048。"""
    service = test_client.app.state.container.custom_scraper
    definition = CustomSourceDefinition.model_validate(
        {
            **DEFINITION,
            "codeNormalize": [
                {
                    "pattern": r"\bFC2[-_ ]?PPV[-_ ]?(\d+)\b",
                    "replacement": "FC2-\\1",
                    "regex": True,
                }
            ],
        }
    )
    html = (
        '<html><body><h1>FC2 作品</h1>'
        '<p class="code">識別碼: fc2-ppv-5015048</p></body></html>'
    )
    detail = service.parse_detail_html(html, "http://mock.local/detail/fc2", definition)
    assert detail["code"] == "FC2-5015048"

    # 没有配置规则时也要统一大写
    plain = CustomSourceDefinition.model_validate(DEFINITION)
    detail_plain = service.parse_detail_html(html, "http://mock.local/detail/fc2", plain)
    assert detail_plain["code"] == "FC2-PPV-5015048"


def test_normalize_code_only_strips_separators() -> None:
    """通用归一化只做去分隔符 + 大写，站点特有的写法差异交给规则处理。"""
    from server.app.services.movie_service import normalize_code

    assert normalize_code("ABC-123") == normalize_code("abc 123") == "ABC123"
    # FC2 的 PPV 标记属于站点写法，不在通用归一化里写死
    assert normalize_code("FC2-PPV-5015048") == "FC2PPV5015048"
    assert normalize_code("FC2-5015048") == "FC25015048"


def test_normalize_existing_codes_by_rules(test_client: TestClient) -> None:
    """存量番号重写：按规则改写影片、墓碑、失败队列，dryRun 只统计不落库。"""
    headers = _login_headers(test_client)
    created = test_client.post(
        "/api/custom-sources",
        json={
            "name": "FC2 源",
            "enabled": True,
            "definition": {
                **DEFINITION,
                "codeNormalize": [
                    {
                        "pattern": r"\bFC2[-_ ]?PPV[-_ ]?(\d+)\b",
                        "replacement": "FC2-\\1",
                        "regex": True,
                    }
                ],
            },
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    for ext, code in (("e1", "fc2-ppv-5015048"), ("e2", "abc-123")):
        resp = test_client.post(
            "/api/movies/ingest",
            json={
                "sourceId": source_id,
                "externalId": ext,
                "title": f"标题 {ext}",
                "code": code,
                "detailUrl": f"http://mock.local/detail/{ext}",
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text

    db = test_client.app.state.container.db
    with db.session() as conn:
        conn.execute(
            "INSERT INTO deleted_movies (source_id, external_id, title, code, deleted_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (source_id, "tomb1", "墓碑", "FC2-PPV-5015048", utc_now_iso()),
        )
        conn.execute(
            "INSERT INTO scrape_failures "
            "(source_id, external_id, title, code, first_failed_at, last_attempt_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (source_id, "fail1", "失败", "fc2-ppv-777", utc_now_iso(), utc_now_iso()),
        )

    preview = test_client.post(
        "/api/movies/normalize-codes", json={"dryRun": True}, headers=headers
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["updated"] == 3
    # 预览不落库
    with db.session() as conn:
        assert conn.execute(
            "SELECT code FROM movies WHERE external_id = 'e1'"
        ).fetchone()["code"] == "FC2-PPV-5015048"

    run = test_client.post("/api/movies/normalize-codes", json={}, headers=headers)
    assert run.status_code == 200, run.text
    assert run.json()["updated"] == 3
    with db.session() as conn:
        assert conn.execute(
            "SELECT code FROM movies WHERE external_id = 'e1'"
        ).fetchone()["code"] == "FC2-5015048"
        assert conn.execute(
            "SELECT code FROM movies WHERE external_id = 'e2'"
        ).fetchone()["code"] == "ABC-123"
        assert conn.execute(
            "SELECT code FROM deleted_movies WHERE external_id = 'tomb1'"
        ).fetchone()["code"] == "FC2-5015048"
        assert conn.execute(
            "SELECT code FROM scrape_failures WHERE external_id = 'fail1'"
        ).fetchone()["code"] == "FC2-777"


def test_site_group_key_normalizes_protocol_and_trailing_slash() -> None:
    """站点分组键：去协议、去路径与末尾斜杠，只保留小写主机名。"""
    assert site_group_key("http://www.test.com") == "www.test.com"
    assert site_group_key("https://www.test.com") == "www.test.com"
    assert site_group_key("https://www.test.com/") == "www.test.com"
    assert site_group_key("  HTTPS://WWW.TEST.COM/list?page=2  ") == "www.test.com"
    assert site_group_key("/relative/list/{page}") == ""
    assert site_group_key("") == ""


def test_batch_scrape_groups_same_site_and_runs_parallel_groups(test_client: TestClient) -> None:
    """批量采集：同站点多个源归为一组串行，不同站点并行，结果按源汇总。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    def create(name: str, base_url: str) -> str:
        definition = copy.deepcopy(DEFINITION)
        definition["baseUrl"] = base_url
        resp = test_client.post(
            "/api/custom-sources",
            json={"name": name, "enabled": True, "definition": definition},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    # 同一个域名的不同写法应归到同一组，另一个域名单独成组
    same_a = create("同站A", "http://mock.local")
    same_b = create("同站B", "https://mock.local/")
    other = create("异站", "https://other.local/")

    resp = test_client.post(
        "/api/scrape/run-batch",
        json={"sourceIds": [same_a, same_b, other], "pages": 1, "skipExisting": True},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sourceCount"] == 3
    assert body["groupCount"] == 2
    assert body["succeeded"] == 3
    # 三个源采到同一番号，只允许入库 1 部（跨源按番号去重）
    assert body["savedCount"] == 1
    assert test_client.get("/api/movies", headers=headers).json()["total"] == 1
    assert {item["group"] for item in body["items"]} == {"mock.local", "other.local"}
    assert [item["group"] for item in body["items"]].count("mock.local") == 2

    # 按源查询进度：批量结束后各源快照仍可单独查看
    progress = test_client.get(f"/api/scrape/progress?sourceId={same_a}", headers=headers).json()
    assert progress["sourceId"] == same_a
    assert progress["running"] is False
    assert progress["status"] == "ok"

    aggregate = test_client.get("/api/scrape/progress", headers=headers).json()
    assert aggregate["finishedCount"] == 3
    assert len(aggregate["sources"]) == 3


def test_batch_scrape_requires_enabled_sources(test_client: TestClient) -> None:
    headers = _login_headers(test_client)
    resp = test_client.post("/api/scrape/run-batch", json={}, headers=headers)
    assert resp.status_code == 400


def test_same_site_runs_are_strictly_serialized(test_client: TestClient) -> None:
    """同一域名的多个采集源必须严格串行，不同域名才允许并行（风控要求）。"""
    headers = _login_headers(test_client)
    movies = test_client.app.state.container.movies

    def create(name: str, base_url: str) -> str:
        definition = copy.deepcopy(DEFINITION)
        definition["baseUrl"] = base_url
        resp = test_client.post(
            "/api/custom-sources",
            json={"name": name, "enabled": True, "definition": definition},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text
        return resp.json()["id"]

    same_a = create("同站A", "http://mock.local")
    same_b = create("同站B", "https://mock.local/")
    other = create("异站", "https://other.local/")

    # 站点锁必须按归一化后的主机名共享
    assert movies._site_lock(same_a) is movies._site_lock(same_b)
    assert movies._site_lock(same_a) is not movies._site_lock(other)

    events: list[tuple[str, str]] = []

    async def fake_impl(**kwargs: Any) -> dict[str, Any]:
        sid = str(kwargs.get("source_id") or "")
        events.append(("start", sid))
        await asyncio.sleep(0.05)
        events.append(("end", sid))
        return {"savedCount": 0, "message": "ok"}

    movies._run_scrape_impl = fake_impl  # type: ignore[method-assign]

    async def run_all() -> None:
        await asyncio.gather(
            movies.run_scrape(source_id=same_a),
            movies.run_scrape(source_id=same_b),
            movies.run_scrape(source_id=other),
        )

    asyncio.run(run_all())

    def interval(sid: str) -> tuple[int, int]:
        return events.index(("start", sid)), events.index(("end", sid))

    a = interval(same_a)
    b = interval(same_b)
    # 同站点的两个源区间不允许重叠（严格串行）
    assert a[1] < b[0] or b[1] < a[0]
    # 异站源可以与同站源并行（它的开始早于同站任务结束）
    assert events.index(("start", other)) < max(a[1], b[1])


def test_movie_source_name_and_tombstone_management(test_client: TestClient) -> None:
    """影片要返回采集源名称；墓碑要能统计、搜索、单条移出与整体清空。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "墓碑测试源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    payload = {
        "sourceId": source_id,
        "action": "list",
        "page": 1,
        "pages": 1,
        "skipExisting": True,
        "fetchDetails": True,
    }
    assert test_client.post("/api/scrape/run", json=payload, headers=headers).status_code == 200

    listing = test_client.get(f"/api/movies?sourceId={source_id}", headers=headers).json()
    assert listing["total"] == 1
    movie = listing["items"][0]
    # 列表与详情都应带采集源展示名，而不是只给 source_id
    assert movie["sourceName"] == "墓碑测试源"
    detail = test_client.get(f"/api/movies/{movie['id']}", headers=headers).json()
    assert detail["sourceName"] == "墓碑测试源"

    # 删除影片会留下墓碑
    assert test_client.delete(f"/api/movies/{movie['id']}", headers=headers).status_code == 200
    tombstones = test_client.get("/api/movies/tombstones", headers=headers).json()
    assert tombstones["total"] == 1
    item = tombstones["items"][0]
    assert item["sourceId"] == source_id
    assert item["sourceName"] == "墓碑测试源"
    assert item["externalId"] == movie["externalId"]

    # 墓碑存在时重新采集应跳过该条目
    again = test_client.post("/api/scrape/run", json=payload, headers=headers)
    assert again.status_code == 200
    assert again.json()["savedCount"] == 0
    assert again.json()["tombstoneSkipped"] == 1

    # 搜索墓碑
    found = test_client.get(
        "/api/movies/tombstones", params={"keyword": movie["title"]}, headers=headers
    ).json()
    assert found["total"] == 1

    # 单条移出墓碑后可以重新采集入库
    removed = test_client.delete(
        f"/api/movies/tombstones/{source_id}/{movie['externalId']}", headers=headers
    )
    assert removed.status_code == 200
    assert test_client.get("/api/movies/tombstones", headers=headers).json()["total"] == 0
    restored = test_client.post("/api/scrape/run", json=payload, headers=headers)
    assert restored.status_code == 200
    assert restored.json()["savedCount"] == 1

    # 再次删除生成墓碑后，整体清空
    listing = test_client.get(f"/api/movies?sourceId={source_id}", headers=headers).json()
    test_client.delete(f"/api/movies/{listing['items'][0]['id']}", headers=headers)
    cleared = test_client.delete("/api/movies/tombstones", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json()["deleted"] == 1
    assert test_client.get("/api/movies/tombstones", headers=headers).json()["total"] == 0


def test_running_scrape_log_visible_before_finish(test_client: TestClient) -> None:
    """采集开始就要有 running 日志；结束时复用同一行，不产生重复记录。"""
    headers = _login_headers(test_client)
    movies = test_client.app.state.container.movies

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "日志测试源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    started_at = utc_now_iso()
    log_id = movies._start_scrape_log(source_id, started_at)
    assert log_id
    # 模拟采集中：写入进度并回写 running 日志
    movies._source_progress[source_id] = {
        **movies._new_progress(source_id, "日志测试源"),
        "running": True,
        "status": "running",
        "processed": 3,
        "message": "第 1/2 页 · 正在解析",
        "currentTitle": "AAA-001",
    }
    movies._touch_running_log(source_id)

    logs = test_client.get(
        f"/api/custom-sources/{source_id}/logs", headers=headers
    ).json()["items"]
    assert len(logs) == 1
    assert logs[0]["status"] == "running"
    assert logs[0]["finishedAt"] == ""
    assert logs[0]["listItemCount"] == 3
    assert logs[0]["message"] == "第 1/2 页 · 正在解析"

    # 采集结束：复用同一行改成 ok
    movies._record_scrape_log(
        source_id,
        started_at,
        status="ok",
        result={"savedCount": 2, "listItemCount": 5, "message": "采集完成"},
        log_id=log_id,
    )
    logs = test_client.get(
        f"/api/custom-sources/{source_id}/logs", headers=headers
    ).json()["items"]
    assert len(logs) == 1
    assert logs[0]["status"] == "ok"
    assert logs[0]["savedCount"] == 2
    assert logs[0]["finishedAt"] != ""


def test_abandon_failed_items(test_client: TestClient) -> None:
    """一直失败的条目可以直接放弃：移出失败队列并加入墓碑，之后不再采集/重试。"""
    headers = _login_headers(test_client)
    movies = test_client.app.state.container.movies

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "放弃测试源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    movies._record_scrape_failure(
        source_id,
        {"externalId": "AAA-001", "title": "坏条目一", "detailUrl": "https://www.test.com/a/AAA-001"},
        "详情页 404",
    )
    failures = test_client.get(
        f"/api/custom-sources/{source_id}/failures", headers=headers
    ).json()
    assert failures["unresolvedCount"] == 1

    # 单条放弃：移出队列 + 写墓碑
    abandoned = test_client.delete(
        f"/api/custom-sources/{source_id}/failures/AAA-001", headers=headers
    )
    assert abandoned.status_code == 200
    assert test_client.get(
        f"/api/custom-sources/{source_id}/failures", headers=headers
    ).json()["unresolvedCount"] == 0
    tombstones = test_client.get("/api/movies/tombstones", headers=headers).json()
    assert tombstones["total"] == 1
    assert tombstones["items"][0]["externalId"] == "AAA-001"
    assert tombstones["items"][0]["title"] == "坏条目一"

    # 全部放弃：一次清掉剩余失败条目
    for ext in ("AAA-002", "AAA-003"):
        movies._record_scrape_failure(
            source_id,
            {"externalId": ext, "title": f"坏条目 {ext}", "detailUrl": f"https://www.test.com/a/{ext}"},
            "详情页 404",
        )
    cleared = test_client.delete(
        f"/api/custom-sources/{source_id}/failures", headers=headers
    )
    assert cleared.status_code == 200
    assert cleared.json()["abandoned"] == 2
    assert test_client.get(
        f"/api/custom-sources/{source_id}/failures", headers=headers
    ).json()["unresolvedCount"] == 0
    assert test_client.get("/api/movies/tombstones", headers=headers).json()["total"] == 3


def test_custom_source_list_includes_last_scrape_stats(test_client: TestClient) -> None:
    """采集规则列表要直接带上次采集的时间与解析/入库/跳过统计，不用点开日志。"""
    headers = _login_headers(test_client)
    movies = test_client.app.state.container.movies

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "统计测试源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    items = test_client.get("/api/custom-sources", headers=headers).json()["items"]
    assert items[0]["lastScrape"] is None

    movies._record_scrape_log(
        source_id,
        utc_now_iso(),
        status="ok",
        result={
            "listItemCount": 24,
            "savedCount": 3,
            "skippedCount": 19,
            "tombstoneSkipped": 2,
            "noMagnetSkipped": 1,
            "detailFailedCount": 1,
            "message": "采集完成",
        },
    )
    items = test_client.get("/api/custom-sources", headers=headers).json()["items"]
    stat = items[0]["lastScrape"]
    assert stat is not None
    assert stat["status"] == "ok"
    assert stat["startedAt"]
    assert stat["listItemCount"] == 24
    assert stat["savedCount"] == 3
    assert stat["skippedCount"] == 19
    assert stat["tombstoneSkipped"] == 2
    assert stat["noMagnetSkipped"] == 1
    assert stat["detailFailedCount"] == 1
    assert stat["message"] == "采集完成"


def test_tombstone_stores_and_matches_code(test_client: TestClient) -> None:
    """墓碑要存番号；判断是否删除过时，外部 ID 或番号任一命中就跳过（番号跨源匹配）。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    created = test_client.post(
        "/api/custom-sources",
        json={"name": "番号墓碑源", "enabled": True, "definition": DEFINITION},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    payload = {
        "sourceId": source_id,
        "action": "list",
        "page": 1,
        "pages": 1,
        "skipExisting": True,
        "fetchDetails": True,
    }
    assert test_client.post("/api/scrape/run", json=payload, headers=headers).status_code == 200
    movie = test_client.get(f"/api/movies?sourceId={source_id}", headers=headers).json()["items"][0]
    assert movie["code"] == "AAA-001"

    assert test_client.delete(f"/api/movies/{movie['id']}", headers=headers).status_code == 200
    tombstone = test_client.get("/api/movies/tombstones", headers=headers).json()["items"][0]
    assert tombstone["code"] == "AAA-001"
    # 按番号也能搜到墓碑
    found = test_client.get(
        "/api/movies/tombstones", params={"keyword": "AAA-001"}, headers=headers
    ).json()
    assert found["total"] == 1

    movies = test_client.app.state.container.movies
    # 同源、不同外部 ID，但番号一致（大小写/分隔符不同）→ 视为已删除
    assert movies._is_tombstoned(source_id, "another-external-id", "aaa001") is True
    assert movies._is_tombstoned(source_id, "another-external-id", "aaa 001") is True
    # 其它采集源同番号也跳过（番号最准确）
    assert movies._is_tombstoned("custom_other", "whatever", "AAA-001") is True
    # 番号不同、外部 ID 也不同 → 不在墓碑里
    assert movies._is_tombstoned(source_id, "another-external-id", "BBB-999") is False
    assert movies._is_tombstoned(source_id, "another-external-id") is False


def test_existing_library_skips_same_code_across_sources(test_client: TestClient) -> None:
    """不同采集源采到同一番号时，要按番号识别为已存在并跳过，不能重复入库。"""
    headers = _login_headers(test_client)
    _install_fake_fetch(test_client)

    source_ids: list[str] = []
    for name in ("番号去重源A", "番号去重源B"):
        created = test_client.post(
            "/api/custom-sources",
            json={"name": name, "enabled": True, "definition": DEFINITION},
            headers=headers,
        )
        assert created.status_code == 201, created.text
        source_ids.append(created.json()["id"])

    payload = {
        "action": "list",
        "page": 1,
        "pages": 1,
        "skipExisting": True,
        "fetchDetails": True,
    }

    first = test_client.post(
        "/api/scrape/run", json={**payload, "sourceId": source_ids[0]}, headers=headers
    )
    assert first.status_code == 200
    assert first.json()["savedCount"] == 1

    # 第二个源是不同 sourceId（外部 ID 不会撞），但番号相同 → 必须跳过
    second = test_client.post(
        "/api/scrape/run", json={**payload, "sourceId": source_ids[1]}, headers=headers
    )
    assert second.status_code == 200
    body = second.json()
    assert body["savedCount"] == 0
    assert body["skippedCount"] == 1
    assert body["noMagnetSkipped"] == 1
    assert any("同番号" in line for line in body["logs"])

    assert test_client.get("/api/movies", headers=headers).json()["total"] == 1

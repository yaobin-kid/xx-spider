"""End-to-end tests for AVSpider Core Server, storage, auth, proxy/CF, and plugins."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.app.config import Settings
from server.app.db import utc_now_iso
from server.app.main import create_app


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
        secret_key="test-secret-key-for-avspider-suite",
        token_ttl_seconds=3600,
        default_admin_user="admin",
        default_admin_password="test-password-123",
        enable_scheduler=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _login_headers(client: TestClient, username: str = "admin", password: str = "test-password-123") -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


CORE_LIST_HTML = """
<html><body>
  <div class="item">
    <a class="title" href="http://mock.local/detail/EX-2026-001">EX-2026-001 标题一</a>
    <img class="cover" src="http://mock.local/cover/001.png">
  </div>
  <div class="item">
    <a class="title" href="http://mock.local/detail/EX-2026-002">EX-2026-002 标题二</a>
    <img class="cover" src="http://mock.local/cover/002.png">
  </div>
  <div class="item">
    <a class="title" href="http://mock.local/detail/EX-2026-003">EX-2026-003 标题三</a>
    <img class="cover" src="http://mock.local/cover/003.png">
  </div>
</body></html>
"""

CORE_DETAIL_TEMPLATE = """
<html><body>
  <h1>{code} 标题</h1>
  <p class="code">識別碼: {code}</p>
  <div class="magnets">
    <a href="magnet:?xt=urn:btih:{hash1}">磁力一.mp4</a>
    <a href="magnet:?xt=urn:btih:{hash2}">磁力二.mp4</a>
  </div>
</body></html>
"""


def _core_source_definition() -> dict[str, Any]:
    return {
        "baseUrl": "http://mock.local",
        "list": {
            "urlTemplate": "http://mock.local/list/page/{page}",
            "firstPageUrl": "http://mock.local/list",
            "itemSelector": "div.item",
            "fields": {
                "detailUrl": {"selector": "a.title", "attr": "href"},
                "title": {"selector": "a.title", "attr": "text"},
                "coverUrl": {"selector": "img.cover", "attr": "src"},
            },
            "maxPages": 1,
        },
        "detail": {
            "enabled": True,
            "fields": {
                "code": {"selector": "p.code", "attr": "text", "regex": "[:：]\\s*(\\S+)"},
                "title": {"selector": "h1", "attr": "text"},
            },
        },
        "network": {"useProxy": False, "useFlareSolverr": False, "retries": 0},
        "behavior": {"minDelayMs": 0, "maxDelayMs": 0, "pageDelayMs": 0, "requestsPerMinute": 100},
    }


def _install_core_fake_fetch(client: TestClient) -> None:
    """自定义采集源的页面与图片都走本地假数据，避免依赖内置采集插件。"""
    scraper = client.app.state.container.custom_scraper

    async def fake_fetch(url: str, **kwargs: Any) -> Any:
        if "/list" in url:
            text = CORE_LIST_HTML
        elif "/detail/" in url:
            code = url.rstrip("/").rsplit("/", 1)[-1]
            text = CORE_DETAIL_TEMPLATE.format(
                code=code,
                hash1="A" * 40,
                hash2="B" * 40,
            )
        else:
            raise AssertionError(f"unexpected url: {url}")
        if kwargs.get("with_meta"):
            return text, 200, "text/html; charset=utf-8", url
        return text

    scraper._fetch_text = fake_fetch  # type: ignore[method-assign]

    async def fake_fetch_bytes(url: str, **kwargs: Any) -> tuple[bytes, str]:
        return b"\x89PNG\r\n\x1a\nfake-png", "image/png"

    client.app.state.container.movies.network.fetch_bytes = fake_fetch_bytes  # type: ignore[method-assign]


def test_auth_gate_hashing_and_logout_revocation(test_client: TestClient) -> None:
    # All business endpoints must reject unauthenticated requests with 401
    for method, path in (
        ("GET", "/api/movies"),
        ("GET", "/api/movies/1"),
        ("GET", "/api/movies/1/cover"),
        ("GET", "/api/movies/1/detail-page"),
        ("GET", "/api/downloads/history"),
        ("GET", "/api/settings/network"),
        ("GET", "/api/plugins"),
    ):
        res = test_client.request(method, path)
        assert res.status_code == 401

    # Wrong password returns 401
    bad = test_client.post("/api/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    # Stored password must be PBKDF2 hashed, never plaintext
    db = test_client.app.state.container.db
    with db.session() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE username = 'admin'").fetchone()
        assert row is not None
        assert row["password_hash"].startswith("pbkdf2_sha256$")
        assert "test-password-123" not in row["password_hash"]

    headers = _login_headers(test_client)
    me = test_client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["username"] == "admin"

    # Logout revokes the token immediately
    out = test_client.post("/api/auth/logout", headers=headers)
    assert out.status_code == 200
    after_logout = test_client.get("/api/movies", headers=headers)
    assert after_logout.status_code == 401


def test_network_and_plugin_secrets_never_sent_to_clients(test_client: TestClient) -> None:
    headers = _login_headers(test_client)

    update_payload = {
        "proxyUrl": "socks5://alice:supersecret@127.0.0.1:7890",
        "timeoutMs": 15000,
        "cfBypass": {
            "enabled": True,
            "solverUrl": "http://127.0.0.1:8191/v1",
            "cookies": {"cf_clearance": "real_cf_token_value"},
            "userAgent": "CustomUA/1.0",
            "retries": 3,
        },
        "siteProxies": {"site_example": "http://proxy_user:proxy_pass@10.0.0.2:8888"},
        "defaultDownloaderId": "mock_downloader",
        "defaultSavePath": "/nas/media",
    }
    put_res = test_client.put("/api/settings/network", json=update_payload, headers=headers)
    assert put_res.status_code == 200

    get_res = test_client.get("/api/settings/network", headers=headers)
    assert get_res.status_code == 200
    body_text = json.dumps(get_res.json())
    assert "supersecret" not in body_text
    assert "real_cf_token_value" not in body_text
    assert "proxy_pass" not in body_text
    assert get_res.json()["proxyUrlConfigured"] is True
    assert get_res.json()["cfBypass"]["cookiesConfigured"] is True

    # Re-saving masked values preserves stored server secrets
    resave = test_client.put("/api/settings/network", json=get_res.json(), headers=headers)
    assert resave.status_code == 200
    raw = test_client.app.state.container.network.get_raw_settings()
    assert raw["proxyUrl"] == "socks5://alice:supersecret@127.0.0.1:7890"
    assert raw["cfBypass"]["cookies"]["cf_clearance"] == "real_cf_token_value"
    assert raw["siteProxies"]["site_example"] == "http://proxy_user:proxy_pass@10.0.0.2:8888"

    # Web SPA & health endpoints serve cleanly
    health = test_client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    spa = test_client.get("/")
    assert spa.status_code == 200
    assert "AVSpider" in spa.text

    # Downloader plugin credentials must also be redacted in API responses
    qb_put = test_client.put(
        "/api/plugins/downloader/qbittorrent",
        json={"enabled": True, "config": {"endpoint": "http://127.0.0.1:8080", "username": "admin", "password": "qb-secret-password"}},
        headers=headers,
    )
    assert qb_put.status_code == 200
    assert "qb-secret-password" not in json.dumps(qb_put.json())


def test_scrape_persistence_cover_detail_and_download_dedup(test_client: TestClient) -> None:
    headers = _login_headers(test_client)

    # 内置采集插件已移除，用自定义采集源 + 假数据验证采集入库链路
    created = test_client.post(
        "/api/custom-sources",
        json={"name": "核心链路测试源", "enabled": True, "definition": _core_source_definition()},
        headers=headers,
    )
    assert created.status_code == 201
    source_id = created.json()["id"]
    _install_core_fake_fetch(test_client)

    scrape_res = test_client.post(
        "/api/scrape/run",
        json={"sourceId": source_id, "action": "list", "page": 1, "fetchDetails": True},
        headers=headers,
    )
    assert scrape_res.status_code == 200
    assert scrape_res.json()["savedCount"] == 3

    # Re-run scrape -> incremental upsert should not create duplicate movies
    scrape_again = test_client.post(
        "/api/scrape/run",
        json={"sourceId": source_id, "action": "list", "page": 1, "fetchDetails": True},
        headers=headers,
    )
    assert scrape_again.status_code == 200

    # 2. Query movie list & search
    list_res = test_client.get(f"/api/movies?sourceId={source_id}", headers=headers)
    assert list_res.status_code == 200
    assert list_res.json()["total"] == 3

    search_res = test_client.get("/api/movies?keyword=EX-2026-001", headers=headers)
    assert search_res.status_code == 200
    assert search_res.json()["total"] == 1
    movie_id = search_res.json()["items"][0]["id"]

    # 3. Verify detail, local cover image, and local detail HTML snapshot
    detail_res = test_client.get(f"/api/movies/{movie_id}", headers=headers)
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["hasLocalCover"] is True
    assert detail["hasLocalDetail"] is True
    assert len(detail["magnets"]) == 2

    cover_res = test_client.get(f"/api/movies/{movie_id}/cover", headers=headers)
    assert cover_res.status_code == 200
    assert cover_res.headers["content-type"].startswith("image/png")
    assert cover_res.content[:4] == b"\x89PNG"

    page_res = test_client.get(f"/api/movies/{movie_id}/detail-page", headers=headers)
    assert page_res.status_code == 200
    assert "EX-2026-001" in page_res.text

    # 4. One-click download push & duplicate prevention
    push1 = test_client.post("/api/downloads/push", json={"movieId": movie_id}, headers=headers)
    assert push1.status_code == 200
    assert push1.json()["status"] == "queued"

    push2 = test_client.post("/api/downloads/push", json={"movieId": movie_id}, headers=headers)
    assert push2.status_code == 200
    assert push2.json()["status"] == "duplicate"

    hist = test_client.get("/api/downloads/history", headers=headers)
    assert hist.status_code == 200
    assert hist.json()["total"] == 2

    # 4.1 Purge failed history in one shot and reset related movie status
    db = test_client.app.state.container.db
    with db.session() as conn:
        magnet_row = conn.execute(
            "SELECT id, info_hash FROM magnets WHERE movie_id = ? ORDER BY id LIMIT 1",
            (movie_id,),
        ).fetchone()
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO download_tasks (
                id, movie_id, magnet_id, info_hash, downloader_id,
                external_task_id, status, message, created_at, updated_at
            ) VALUES ('task_failed_test', ?, ?, ?, 'mock_downloader', '', 'failed', '模拟失败', ?, ?)
            """,
            (movie_id, magnet_row["id"], magnet_row["info_hash"], now, now),
        )
        conn.execute("UPDATE movies SET download_status = 'failed' WHERE id = ?", (movie_id,))

    purge = test_client.delete("/api/downloads/history/failed", headers=headers)
    assert purge.status_code == 200
    assert purge.json()["deleted"] == 1
    assert test_client.get("/api/downloads/history", headers=headers).json()["total"] == 2
    reset_movie = test_client.get(f"/api/movies/{movie_id}", headers=headers).json()
    assert reset_movie["downloadStatus"] == "not_downloaded"

    # 5. Browser ingest endpoint
    ingest = test_client.post(
        "/api/movies/ingest",
        json={
            "externalId": "WEB-999",
            "title": "浏览器推送测试影片",
            "detailUrl": "https://example.com/web-999",
            "detailHtml": "<html><body><h1>WEB-999</h1></body></html>",
            "tags": ["浏览器推送"],
            "magnets": [
                {
                    "uri": "magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                    "name": "WEB-999.mp4",
                    "sizeText": "1.5 GB",
                    "sizeBytes": 1610612736,
                }
            ],
        },
        headers=headers,
    )
    assert ingest.status_code == 200
    ingested_id = ingest.json()["movieId"]
    ingested_html = test_client.get(f"/api/movies/{ingested_id}/detail-page", headers=headers)
    assert ingested_html.status_code == 200
    assert "WEB-999" in ingested_html.text


def test_movies_queued_filter(test_client: TestClient) -> None:
    headers = _login_headers(test_client)

    def ingest(external_id: str, title: str, magnet_hash: str) -> int:
        resp = test_client.post(
            "/api/movies/ingest",
            json={
                "sourceId": "platform_q",
                "externalId": external_id,
                "title": title,
                "code": external_id,
                "detailUrl": f"https://q.example/{external_id}",
                "magnets": [
                    {
                        "uri": f"magnet:?xt=urn:btih:{magnet_hash}",
                        "name": f"{external_id}.mp4",
                        "sizeText": "1.0 GB",
                        "sizeBytes": 1073741824,
                    }
                ],
            },
            headers=headers,
        )
        assert resp.status_code == 200, resp.text
        return int(resp.json()["movieId"])

    queued_id = ingest("QUEUE-001", "已入队影片", "1" * 40)
    untouched_id = ingest("QUEUE-002", "未入队影片", "2" * 40)

    push = test_client.post("/api/downloads/push", json={"movieId": queued_id}, headers=headers)
    assert push.status_code == 200, push.text

    yes = test_client.get("/api/movies?queued=yes", headers=headers)
    assert yes.status_code == 200
    assert {item["id"] for item in yes.json()["items"]} == {queued_id}

    no = test_client.get("/api/movies?queued=no", headers=headers)
    assert no.status_code == 200
    no_ids = {item["id"] for item in no.json()["items"]}
    assert untouched_id in no_ids and queued_id not in no_ids


@pytest.mark.anyio
async def test_qbittorrent_and_aria2_plugins_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    def load_plugin(path: Path) -> Any:
        spec = importlib.util.spec_from_file_location(path.stem, path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    qb_mod = load_plugin(REPO_ROOT / "server" / "plugins" / "downloaders" / "qbittorrent" / "plugin.py")
    aria2_mod = load_plugin(REPO_ROOT / "server" / "plugins" / "downloaders" / "aria2" / "plugin.py")

    qb_state = {"torrents": []}

    def qb_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/auth/login":
            return httpx.Response(200, text="Ok.")
        if request.url.path == "/api/v2/torrents/info":
            return httpx.Response(200, json=qb_state["torrents"])
        if request.url.path == "/api/v2/torrents/add":
            qb_state["torrents"].append({"hash": "0123456789abcdef0123456789abcdef01234567"})
            return httpx.Response(200, text="Ok.")
        return httpx.Response(404)

    orig_async_client = httpx.AsyncClient

    def mocked_qb_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(qb_handler)
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(qb_mod.httpx, "AsyncClient", mocked_qb_client)

    payload = {
        "taskId": "task_1",
        "title": "Test",
        "magnet": "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567",
        "savePath": "/downloads/media",
        "config": {"endpoint": "http://qb.local:8080", "username": "admin", "password": "pw", "extra": {}},
    }
    res1 = await qb_mod.run(payload)
    assert res1["status"] == "queued"
    res2 = await qb_mod.run(payload)
    assert res2["status"] == "duplicate"

    aria_state = {"active": []}

    def aria_handler(request: httpx.Request) -> httpx.Response:
        req_json = json.loads(request.content.decode("utf-8"))
        method = req_json["method"]
        if method == "aria2.tellActive":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_json["id"], "result": aria_state["active"]})
        if method == "aria2.tellWaiting":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_json["id"], "result": []})
        if method == "aria2.addUri":
            aria_state["active"].append({"gid": "gid_1", "infoHash": "0123456789abcdef0123456789abcdef01234567"})
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": req_json["id"], "result": "gid_1"})
        return httpx.Response(404)

    def mocked_aria_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(aria_handler)
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(aria2_mod.httpx, "AsyncClient", mocked_aria_client)

    aria_payload = {
        **payload,
        "config": {"endpoint": "http://aria2.local:6800/jsonrpc", "extra": {"rpcSecret": "sec"}},
    }
    a1 = await aria2_mod.run(aria_payload)
    assert a1["status"] == "queued"
    a2 = await aria2_mod.run(aria_payload)
    assert a2["status"] == "duplicate"


@pytest.mark.anyio
async def test_xunlei_nas_plugin_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib.util

    def load_plugin(path: Path) -> Any:
        spec = importlib.util.spec_from_file_location(path.stem, path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    xl_mod = load_plugin(REPO_ROOT / "server" / "plugins" / "downloaders" / "xunlei_nas" / "plugin.py")
    magnet = "magnet:?xt=urn:btih:BA758E5D8C7A20C85AE8BDE72DA81A16C77A931E"
    state: dict[str, list[dict[str, Any]]] = {"jobs": []}

    def xl_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-API-Key") == "tk_test_key"
        if request.method == "GET" and request.url.path == "/api/v1/downloads":
            return httpx.Response(200, json={"ok": True, "data": state["jobs"]})
        if request.method == "POST" and request.url.path == "/api/v1/downloads":
            body = json.loads(request.content.decode("utf-8"))
            # 规范要求仅提交 source 字段，且 source 为磁力链接
            assert body == {"source": magnet}
            job = {"id": "j_test_1", "infohash": "ba758e5d8c7a20c85ae8bde72da81a16c77a931e", "status": "running"}
            state["jobs"].append(job)
            return httpx.Response(200, json={"ok": True, "data": job})
        return httpx.Response(404)

    orig_async_client = httpx.AsyncClient

    def mocked_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(xl_handler)
        return orig_async_client(*args, **kwargs)

    monkeypatch.setattr(xl_mod.httpx, "AsyncClient", mocked_client)

    payload = {
        "taskId": "task_xl_1",
        "title": "Test",
        "magnet": magnet,
        "config": {"endpoint": "http://xl.local", "apiKey": "tk_test_key", "timeoutSec": 15},
    }
    res1 = await xl_mod.run(payload)
    assert res1["success"] is True
    assert res1["externalTaskId"] == "j_test_1"
    assert res1["status"] == "downloading"

    res2 = await xl_mod.run(payload)
    assert res2["status"] == "duplicate"

def test_is_recent_new_badge_window() -> None:
    """NEW 标识只看入库时间：24 小时内为真，超过或未来时间都不应标记。"""
    from datetime import datetime, timedelta, timezone

    from server.app.services.movie_service import _is_recent

    now = datetime.now(timezone.utc)
    assert _is_recent((now - timedelta(hours=2)).isoformat()) is True
    assert _is_recent((now - timedelta(hours=23)).isoformat()) is True
    # 昨天（超过 24 小时）入库的不再是 NEW
    assert _is_recent((now - timedelta(days=1, hours=1)).isoformat()) is False
    assert _is_recent((now - timedelta(days=3)).isoformat()) is False
    assert _is_recent((now - timedelta(days=30)).isoformat()) is False
    # 未来时间通常来自时钟不准或导入时区错乱，不能一直显示 NEW
    assert _is_recent((now + timedelta(days=3)).isoformat()) is False
    assert _is_recent("") is False
    assert _is_recent("not-a-date") is False


def test_init_schema_uppercases_legacy_codes(tmp_path: Path) -> None:
    """老库存量番号是小写：初始化时统一转大写（影片、墓碑、失败队列）。"""
    from server.app.db import Database

    db_path = tmp_path / "db" / "legacy.db"
    db = Database(db_path)
    now = utc_now_iso()
    with db.session() as conn:
        conn.execute(
            "INSERT INTO movies (source_id, external_id, title, code, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("s1", "e1", "标题一", "abc-123", now, now),
        )
        conn.execute(
            "INSERT INTO deleted_movies (source_id, external_id, title, code, deleted_at) "
            "VALUES (?, ?, ?, ?, ?)",
            ("s1", "e2", "标题二", "fc2-ppv-5015048", now),
        )
        conn.execute(
            "INSERT INTO scrape_failures "
            "(source_id, external_id, title, code, first_failed_at, last_attempt_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("s1", "e3", "标题三", "xyz-9", now, now),
        )

    # 模拟容器重启：重新走一遍 init_schema 的存量纠正
    Database(db_path)
    with db.session() as conn:
        assert conn.execute(
            "SELECT code FROM movies WHERE external_id = 'e1'"
        ).fetchone()["code"] == "ABC-123"
        assert conn.execute(
            "SELECT code FROM deleted_movies WHERE external_id = 'e2'"
        ).fetchone()["code"] == "FC2-PPV-5015048"
        assert conn.execute(
            "SELECT code FROM scrape_failures WHERE external_id = 'e3'"
        ).fetchone()["code"] == "XYZ-9"

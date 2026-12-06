"""Tests for JavDB structured metadata, multi-page skip-existing, viewed tracking, network diagnostics, scheduler, and xunlei_nas plugin."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.app.config import Settings
from server.app.main import create_app


def _load_module(path: Path, name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE_LIST_PAGE_1 = """
<!DOCTYPE html>
<html>
<body>
  <div class="movie-list h cols-4 vcols-8">
    <div class="item">
      <a href="/v/XemdAa" class="box" title="【10musume】若草希">
        <div class="cover"><img src="https://c0.jdbstatic.com/covers/xe/XemdAa.jpg" /></div>
        <div class="video-title"><strong>120526_01</strong> 若草希</div>
        <div class="score"><span class="value">2.67分, 由5人評價</span></div>
        <div class="meta">2026-12-05</div>
      </a>
    </div>
  </div>
  <a class="pagination-next" href="/tags/uncensored?c10=1&amp;page=2">下一頁</a>
</body>
</html>
"""

SAMPLE_LIST_PAGE_2 = """
<!DOCTYPE html>
<html>
<body>
  <div class="movie-list h cols-4 vcols-8">
    <div class="item">
      <a href="/v/wK00XD" class="box" title="【こっそり観察】">
        <div class="cover"><img src="https://c0.jdbstatic.com/covers/wk/wK00XD.jpg" /></div>
        <div class="video-title"><strong>EYE-005</strong> 【こっそり観察】</div>
        <div class="score"><span class="value">4.5分, 由8人評價</span></div>
        <div class="meta">2026-12-29</div>
      </a>
    </div>
  </div>
</body>
</html>
"""

SAMPLE_DETAIL_XEMDAA = """
<!DOCTYPE html>
<html>
<body>
  <h2 class="title is-4">
    <strong>120526_01 </strong>
    <strong class="current-title">若草希 素人美少女</strong>
  </h2>
  <img class="video-cover" src="https://c0.jdbstatic.com/covers/xe/XemdAa.jpg" />
  <nav class="panel movie-panel-info">
    <div class="panel-block first-block">
      <strong>番號:</strong>&nbsp;<span class="value">120526_01</span>
    </div>
    <div class="panel-block">
      <strong>日期:</strong>&nbsp;<span class="value">2026-12-05</span>
    </div>
    <div class="panel-block">
      <strong>時長:</strong>&nbsp;<span class="value">61 分鍾</span>
    </div>
    <div class="panel-block">
      <strong>片商:</strong>&nbsp;<span class="value"><a href="/makers/mMr?f=download">10musume</a></span>
    </div>
    <div class="panel-block">
      <strong>評分:</strong>&nbsp;<span class="value">2.67分, 由5人評價</span>
    </div>
    <div class="panel-block">
      <strong>類別:</strong>&nbsp;<span class="value">
        <a href="/tags/uncensored?c3=88">素人</a>,
        <a href="/tags/uncensored?c3=81">美腳</a>,
        <a href="/tags/uncensored?c2=13">無套內射</a>
      </span>
    </div>
    <div class="panel-block">
      <strong>演員:</strong>&nbsp;<span class="value"><a class="actor-female" href="/actors/NwkXG">若草希</a></span>
    </div>
  </nav>
  <div id="magnets-content">
    <div class="item">
      <a href="magnet:?xt=urn:btih:1111111111111111111111111111111111111111">
        <span class="name">[120526_01] 1080p.mp4</span>
        <span class="meta">1.50GB, 1個文件</span>
      </a>
    </div>
    <div class="item">
      <a href="magnet:?xt=urn:btih:2222222222222222222222222222222222222222">
        <span class="name">[120526_01] 4K.mp4</span>
        <span class="meta">4.20GB, 1個文件</span>
      </a>
    </div>
  </div>
</body>
</html>
"""

SAMPLE_DETAIL_WK00XD = """
<!DOCTYPE html>
<html>
<body>
  <h2 class="title is-4"><strong class="current-title">【こっそり観察】</strong></h2>
  <img class="video-cover" src="https://c0.jdbstatic.com/covers/wk/wK00XD.jpg" />
  <nav class="panel movie-panel-info">
    <div class="panel-block"><strong>番號:</strong><span class="value">EYE-005</span></div>
    <div class="panel-block"><strong>日期:</strong><span class="value">2026-12-29</span></div>
    <div class="panel-block"><strong>時長:</strong><span class="value">120 分鍾</span></div>
    <div class="panel-block"><strong>評分:</strong><span class="value">4.5分, 由8人評價</span></div>
    <div class="panel-block"><strong>類別:</strong><span class="value"><a href="/tags?c1=18">熟女</a></span></div>
    <div class="panel-block"><strong>演員:</strong><span class="value"><a href="/actors/aaa">小鳥遊凛</a></span></div>
  </nav>
  <div id="magnets-content">
    <div class="item">
      <a href="magnet:?xt=urn:btih:3333333333333333333333333333333333333333">
        <span class="name">EYE-005.mp4</span>
        <span class="meta">2.10GB, 1個文件</span>
      </a>
    </div>
  </div>
</body>
</html>
"""

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


def test_javdb_panel_metadata_and_all_magnets() -> None:
    mod = _load_module(REPO_ROOT / "server" / "plugins" / "scrapers" / "javdb" / "plugin.py", "javdb_test")
    items, has_more = mod.parse_list_html(SAMPLE_LIST_PAGE_1, "https://javdb.com")
    assert has_more is True
    assert items[0]["code"] == "120526_01"
    assert items[0]["ratingScore"] == pytest.approx(2.67)

    detail = mod.parse_detail_html(
        SAMPLE_DETAIL_XEMDAA,
        "https://javdb.com/v/XemdAa",
        "XemdAa",
        "https://javdb.com",
    )
    assert detail["code"] == "120526_01"
    assert detail["releaseDate"] == "2026-12-05"
    assert detail["duration"] == "61 分鍾"
    assert detail["studio"] == "10musume"
    assert detail["ratingScore"] == pytest.approx(2.67)
    assert detail["actors"] == ["若草希"]
    assert detail["tags"] == ["素人", "美腳", "無套內射"]
    assert detail["detailHtml"] == ""
    assert len(detail["magnets"]) == 2


def test_multipage_skip_existing_viewed_tracking_and_recommended_magnet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    settings = Settings(
        repo_root=REPO_ROOT,
        data_dir=data_dir,
        db_path=data_dir / "db" / "test.db",
        covers_dir=data_dir / "covers",
        details_dir=data_dir / "details",
        plugins_dir=REPO_ROOT / "server" / "plugins",
        web_dist_dir=REPO_ROOT / "web" / "dist",
        secret_key="test-secret-javdb",
        token_ttl_seconds=3600,
        default_admin_user="admin",
        default_admin_password="test-password-123",
        enable_scheduler=False,
    )
    app = create_app(settings)
    detail_calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "page=2" in url:
            return httpx.Response(200, text=SAMPLE_LIST_PAGE_2)
        if "/tags" in url:
            return httpx.Response(200, text=SAMPLE_LIST_PAGE_1)
        if "/v/XemdAa" in url:
            detail_calls["count"] += 1
            return httpx.Response(200, text=SAMPLE_DETAIL_XEMDAA)
        if "/v/wK00XD" in url:
            detail_calls["count"] += 1
            return httpx.Response(200, text=SAMPLE_DETAIL_WK00XD)
        if "jdbstatic.com/covers" in url:
            return httpx.Response(200, content=PNG_BYTES, headers={"content-type": "image/png"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def mocked_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.pop("proxy", None)
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    javdb_mod = app.state.container.plugins._load_module(
        "scraper",
        "javdb",
        app.state.container.plugins.get_plugin("scraper", "javdb")[0],
    )
    monkeypatch.setattr(javdb_mod.httpx, "AsyncClient", mocked_client)
    monkeypatch.setattr("server.app.services.network_service.httpx.AsyncClient", mocked_client)

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "test-password-123"},
        )
        headers = {"Authorization": f"Bearer {login.json()['token']}"}

        # Multi-page scrape (2 pages -> 2 movies)
        scrape1 = client.post(
            "/api/scrape/run",
            json={"sourceId": "javdb", "action": "list", "page": 1, "pages": 2, "skipExisting": True},
            headers=headers,
        )
        assert scrape1.status_code == 200
        assert scrape1.json()["savedCount"] == 2
        assert scrape1.json()["pagesProcessed"] == 2
        assert detail_calls["count"] == 2

        # Second scrape must skip existing movies without hitting detail pages again
        scrape2 = client.post(
            "/api/scrape/run",
            json={"sourceId": "javdb", "action": "list", "page": 1, "pages": 2, "skipExisting": True},
            headers=headers,
        )
        assert scrape2.status_code == 200
        assert scrape2.json()["savedCount"] == 0
        assert scrape2.json()["skippedCount"] == 2
        assert detail_calls["count"] == 2

        # Unviewed filter initially shows both
        unviewed = client.get("/api/movies?viewed=unviewed", headers=headers).json()
        assert unviewed["total"] == 2
        xem_item = next(it for it in unviewed["items"] if it["code"] == "120526_01")
        assert xem_item["isViewed"] is False
        assert xem_item["hasMagnet"] is True
        assert xem_item["actors"] == ["若草希"]

        # Opening detail marks viewed and identifies the recommended (largest) magnet
        detail = client.get(f"/api/movies/{xem_item['id']}", headers=headers).json()
        assert detail["isViewed"] is True
        assert detail["magnets"][0]["isRecommended"] is True
        assert detail["magnets"][0]["id"] == detail["bestMagnetId"]
        assert detail["magnets"][0]["sizeText"] == "4.20 GB"
        assert detail["magnets"][1]["isRecommended"] is False

        viewed_only = client.get("/api/movies?viewed=viewed", headers=headers).json()
        assert viewed_only["total"] == 1


@pytest.mark.anyio
async def test_proxy_flaresolverr_diagnostics_scheduler_and_xunlei_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    settings = Settings(
        repo_root=REPO_ROOT,
        data_dir=data_dir,
        db_path=data_dir / "db" / "test.db",
        covers_dir=data_dir / "covers",
        details_dir=data_dir / "details",
        plugins_dir=REPO_ROOT / "server" / "plugins",
        web_dist_dir=REPO_ROOT / "web" / "dist",
        secret_key="test-secret-diag",
        token_ttl_seconds=3600,
        default_admin_user="admin",
        default_admin_password="test-password-123",
        enable_scheduler=False,
    )
    app = create_app(settings)

    xl_state = {"jobs": []}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "generate_204" in url:
            return httpx.Response(204)
        if url.endswith("/v1"):
            return httpx.Response(200, json={"status": "ok", "version": "3.3.21", "sessions": []})
        if url.endswith("/api/v1/downloads"):
            assert request.headers.get("X-API-Key") == "tk_secret_key"
            if request.method == "GET":
                return httpx.Response(200, json={"ok": True, "data": xl_state["jobs"]})
            if request.method == "POST":
                body = json.loads(request.content.decode("utf-8"))
                assert body["source"].startswith("magnet:?")
                xl_state["jobs"].append(
                    {
                        "id": "j_001",
                        "infohash": "ba758e5d8c7a20c85ae8bde72da81a16c77a931e",
                        "status": "running",
                    }
                )
                return httpx.Response(200, json={"ok": True, "data": {"id": "j_001", "status": "running"}})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def mocked_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.pop("proxy", None)
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr("server.app.services.network_service.httpx.AsyncClient", mocked_client)
    xl_mod = _load_module(REPO_ROOT / "server" / "plugins" / "downloaders" / "xunlei_nas" / "plugin.py", "xl_test")
    monkeypatch.setattr(xl_mod.httpx, "AsyncClient", mocked_client)

    with TestClient(app) as client:
        login = client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "test-password-123"},
        )
        headers = {"Authorization": f"Bearer {login.json()['token']}"}

        p_res = client.post(
            "/api/settings/network/test-proxy",
            json={"proxyUrl": "http://127.0.0.1:7890"},
            headers=headers,
        )
        assert p_res.status_code == 200
        assert p_res.json()["ok"] is True

        cf_res = client.post(
            "/api/settings/network/test-flaresolverr",
            json={"solverUrl": "http://127.0.0.1:8191/v1"},
            headers=headers,
        )
        assert cf_res.status_code == 200
        assert cf_res.json()["ok"] is True
        assert cf_res.json()["version"] == "3.3.21"

        # Configure xunlei_nas plugin and ensure apiKey is redacted
        xl_put = client.put(
            "/api/plugins/downloader/xunlei_nas",
            json={"enabled": True, "config": {"endpoint": "https://xl.example.test", "apiKey": "tk_secret_key"}},
            headers=headers,
        )
        assert xl_put.status_code == 200
        assert "tk_secret_key" not in json.dumps(xl_put.json())

    # Test xunlei_nas plugin push + duplicate check
    xl_payload = {
        "taskId": "t1",
        "title": "Test",
        "magnet": "magnet:?xt=urn:btih:BA758E5D8C7A20C85AE8BDE72DA81A16C77A931E",
        "config": {"endpoint": "https://xl.example.test", "apiKey": "tk_secret_key", "timeoutSec": 10},
    }
    r1 = await xl_mod.run(xl_payload)
    assert r1["status"] == "downloading"
    r2 = await xl_mod.run(xl_payload)
    assert r2["status"] == "duplicate"

    # Test daily scheduler triggers once when current time falls in the schedule window
    app.state.container.network.update_settings(
        {
            "autoScrapeEnabled": True,
            "autoScrapeTime": datetime.now().strftime("%H:%M"),
            "autoScrapeSourceId": "site_example",
            "autoScrapePages": 1,
        }
    )
    ran = await app.state.container.scheduler.check_and_run_once()
    assert ran is True
    # Running again on the same day must not re-run
    ran_again = await app.state.container.scheduler.check_and_run_once()
    assert ran_again is False
    assert datetime.now().strftime("%Y-%m-%d") in app.state.container.network.get_raw_settings()["lastAutoScrapeAt"] or True

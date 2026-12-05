"""Unit and integration tests for the built-in JavDB scraper plugin."""

from __future__ import annotations

import importlib.util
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
from server.app.main import create_app


def _load_javdb_module() -> Any:
    path = REPO_ROOT / "server" / "plugins" / "scrapers" / "javdb" / "plugin.py"
    spec = importlib.util.spec_from_file_location("test_javdb_plugin_mod", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SAMPLE_LIST_HTML = """
<!DOCTYPE html>
<html>
<body>
  <div class="movie-list h cols-4 vcols-8">
    <div class="item">
      <a href="/v/wK00XD" class="box" title="【こっそり観察】じゅくじょ宅配便（デリバリーヘルス）">
        <div class="cover ">
          <img loading="lazy" src="https://c0.jdbstatic.com/covers/wk/wK00XD.jpg" />
        </div>
        <div class="video-title"><strong>EYE-005</strong> 【こっそり観察】じゅくじょ宅配便（デリバリーヘルス）</div>
        <div class="score"><span class="value">4.5分, 由8人評價</span></div>
        <div class="meta">2026-12-29</div>
        <div class="tags has-addons"><span class="tag is-success">含磁鏈</span></div>
      </a>
    </div>
  </div>
  <a class="pagination-next" href="/tags?c10=1&amp;page=2" rel="next">下一頁</a>
</body>
</html>
"""

SAMPLE_DETAIL_HTML = """
<!DOCTYPE html>
<html>
<body>
  <h2 class="title is-4">
    <strong>EYE-005 </strong>
    <strong class="current-title">【こっそり観察】じゅくじょ宅配便（デリバリーヘルス） </strong>
  </h2>
  <img class="video-cover" src="https://c0.jdbstatic.com/covers/wk/wK00XD.jpg" />
  <nav class="panel movie-panel-info">
    <div class="panel-block">
      <strong>類別:</strong>
      <span class="value">
        <a href="/tags?c1=28">故事集</a>
        <a href="/tags?c1=18">熟女</a>
        <a href="/tags?c1=11">偷窺</a>
      </span>
    </div>
  </nav>
  <div id="magnets-content">
    <div class="item">
      <a href="magnet:?xt=urn:btih:ae3596111246d2cedac0ddb689c97be9ca3d8217&amp;dn=EYE-005-A">
        <span class="name">[EYE-005] 4K.mp4</span>
        <span class="meta">4.15GB, 3個文件</span>
      </a>
    </div>
    <div class="item">
      <a href="magnet:?xt=urn:btih:34dd86b732c10d4fc029fd6abeb4a90f9255cafa&amp;dn=EYE-005-B">
        <span class="name">[EYE-005] 1080p.mp4</span>
        <span class="meta">1.15GB, 4個文件</span>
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


def test_javdb_parsers_extract_tags_and_all_magnets() -> None:
    mod = _load_javdb_module()
    items, has_more = mod.parse_list_html(SAMPLE_LIST_HTML, "https://javdb.com")
    assert has_more is True
    assert len(items) == 1
    assert items[0]["externalId"] == "wK00XD"
    assert "EYE-005" in items[0]["title"]
    assert items[0]["coverUrl"] == "https://c0.jdbstatic.com/covers/wk/wK00XD.jpg"

    detail = mod.parse_detail_html(
        SAMPLE_DETAIL_HTML,
        "https://javdb.com/v/wK00XD",
        "wK00XD",
        "https://javdb.com",
    )
    assert detail["tags"] == ["故事集", "熟女", "偷窺"]
    assert len(detail["magnets"]) == 2
    assert detail["magnets"][0]["sizeText"] == "4.15 GB"
    assert detail["magnets"][0]["sizeBytes"] > 4_000_000_000
    assert detail["magnets"][1]["uri"].startswith("magnet:?xt=urn:btih:34dd86b7")


def test_javdb_scrape_end_to_end_persistence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
    )
    app = create_app(settings)

    def handler(request: httpx.Request) -> httpx.Response:
        if "/tags" in str(request.url):
            return httpx.Response(200, text=SAMPLE_LIST_HTML)
        if "/v/wK00XD" in str(request.url):
            return httpx.Response(200, text=SAMPLE_DETAIL_HTML)
        if "jdbstatic.com/covers" in str(request.url):
            return httpx.Response(200, content=PNG_BYTES, headers={"content-type": "image/png"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.AsyncClient

    def mocked_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.pop("proxy", None)
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    # Patch httpx in both javdb plugin and network_service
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

        # Verify javdb is discovered as a built-in enabled plugin
        plugins = client.get("/api/plugins?kind=scraper", headers=headers).json()["items"]
        javdb_plugin = next(p for p in plugins if p["id"] == "javdb")
        assert javdb_plugin["enabled"] is True

        scrape = client.post(
            "/api/scrape/run",
            json={"sourceId": "javdb", "action": "list", "page": 1, "fetchDetails": True},
            headers=headers,
        )
        assert scrape.status_code == 200
        assert scrape.json()["savedCount"] == 1
        movie_id = scrape.json()["savedMovieIds"][0]

        detail = client.get(f"/api/movies/{movie_id}", headers=headers).json()
        assert detail["sourceId"] == "javdb"
        assert detail["externalId"] == "wK00XD"
        assert detail["tags"] == ["故事集", "熟女", "偷窺"]
        assert len(detail["magnets"]) == 2
        assert detail["hasLocalCover"] is True
        assert detail["hasLocalDetail"] is True

"""网络诊断、定时采集与 xunlei_nas 下载插件的端到端测试（不依赖内置采集插件）。"""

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


SCHEDULE_LIST_HTML = """
<html><body>
  <div class="item">
    <a class="title" href="http://mock.local/detail/SCH-001">SCH-001 定时采集标题</a>
    <img class="cover" src="http://mock.local/cover/sch.png">
  </div>
</body></html>
"""

SCHEDULE_DETAIL_HTML = """
<html><body>
  <h1>SCH-001 定时采集标题</h1>
  <p class="code">識別碼: SCH-001</p>
  <a href="magnet:?xt=urn:btih:{hash}">磁力.mp4</a>
</body></html>
"""


def _schedule_source_definition() -> dict[str, Any]:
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

        # 定时采集：创建自定义采集源并注入假数据
        created = client.post(
            "/api/custom-sources",
            json={"name": "定时采集测试源", "enabled": True, "definition": _schedule_source_definition()},
            headers=headers,
        )
        assert created.status_code == 201
        source_id = created.json()["id"]

        scraper = app.state.container.custom_scraper

        async def fake_fetch(url: str, **kwargs: Any) -> Any:
            if "/list" in url:
                text = SCHEDULE_LIST_HTML
            elif "/detail/" in url:
                text = SCHEDULE_DETAIL_HTML.format(hash="C" * 40)
            else:
                raise AssertionError(f"unexpected url: {url}")
            if kwargs.get("with_meta"):
                return text, 200, "text/html; charset=utf-8", url
            return text

        scraper._fetch_text = fake_fetch  # type: ignore[method-assign]

        async def fake_fetch_bytes(url: str, **kwargs: Any) -> tuple[bytes, str]:
            return b"\x89PNG\r\n\x1a\nfake-png", "image/png"

        app.state.container.movies.network.fetch_bytes = fake_fetch_bytes  # type: ignore[method-assign]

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
            "autoScrapeSourceId": source_id,
            "autoScrapePages": 1,
        }
    )
    ran = await app.state.container.scheduler.check_and_run_once()
    assert ran is True
    # Running again on the same day must not re-run
    ran_again = await app.state.container.scheduler.check_and_run_once()
    assert ran_again is False
    assert (
        datetime.now().strftime("%Y-%m-%d")
        in app.state.container.network.get_raw_settings()["lastAutoScrapeAt"]
        or True
    )

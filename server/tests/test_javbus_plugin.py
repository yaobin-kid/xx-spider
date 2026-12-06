"""JavBus scraper plugin parsing and protocol tests (offline fixtures)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_PATH = REPO_ROOT / "server" / "plugins" / "scrapers" / "javbus" / "plugin.py"

LIST_HTML = """
<div class="item">
  <a class="movie-box" href="https://www.javbus.com/112926-001">
    <div class="photo-frame"><img src="/imgs/thumbs/22oa.jpg" title="サンプル作品"/></div>
    <div class="photo-info">
      <span>サンプル作品<br/>
        <div style="white-space:normal;"><button disabled>高清</button></div>
        <date>112926-001</date> / <date>2026-11-29</date>
      </span>
    </div>
  </a>
</div>
<a href="/uncensored/page/2" id="next">下一頁</a>
"""

DETAIL_HTML = """
<html><head><title>112926-001 サンプル作品 - JavBus</title></head><body>
<h3>112926-001 サンプル作品</h3>
<div class="bigImage"><img src="/imgs/cover/22oa_b.jpg"/></div>
<div class="col-md-3 info">
  <p><span class="header">識別碼:</span> <span>112926-001</span></p>
  <p><span class="header">發行日期:</span> 2026-11-29</p>
  <p><span class="header">長度:</span> 91分鐘</p>
  <p><span class="header">製作商:</span> <a href="/uncensored/studio/3n">カリビアンコム</a></p>
  <p class="header">類別:</p>
  <p>
    <span class="genre"><a href="/uncensored/genre/gre084">內射</a></span>
    <span class="genre"><a href="/uncensored/genre/i">舔陰</a></span>
  </p>
  <p class="star-show"><span class="header">演員</span>:</p>
  <div class="star-box"><div class="star-name"><a href="/uncensored/star/13mu" title="夏目りんか">夏目りんか</a></div></div>
</div>
<script>
  var gid = 12561856971;
  var uc = 1;
  var img = '/imgs/cover/22oa_b.jpg';
  var lang = 'zh';
</script>
</body></html>
"""

AJAX_HTML = """
<tr height="35px">
  <td width="70%"><a href="magnet:?xt=urn:btih:062FC78041166BB305AE2935331F8EB1FCDB231D&dn=demo.mp4">demo.mp4 <a class="btn">高清</a></a></td>
  <td>1005.11MB</td><td>2026-11-28</td>
</tr>
<tr height="35px">
  <td width="70%"><a href="magnet:?xt=urn:btih:D8A0519BA13B3ECC63E39ADB371CB9E6DF2E2AAA&dn=demo2">demo2</a></td>
  <td>4.08GB</td><td>2026-11-28</td>
</tr>
"""


def _load_plugin() -> Any:
    spec = importlib.util.spec_from_file_location("javbus_plugin_test", PLUGIN_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_javbus_parse_fixtures() -> None:
    mod = _load_plugin()
    items, has_more = mod._parse_list(LIST_HTML, "https://www.javbus.com/uncensored", 30)
    assert has_more is True
    assert len(items) == 1
    assert items[0]["externalId"] == "112926-001"
    assert items[0]["code"] == "112926-001"
    assert items[0]["releaseDate"] == "2026-11-29"
    assert items[0]["title"] == "サンプル作品"

    detail = mod._parse_detail(DETAIL_HTML, "https://www.javbus.com/112926-001")
    assert detail["code"] == "112926-001"
    assert detail["releaseDate"] == "2026-11-29"
    assert detail["duration"] == "91分鐘"
    assert detail["studio"] == "カリビアンコム"
    assert detail["actors"] == ["夏目りんか"]
    assert detail["tags"] == ["內射", "舔陰"]
    assert detail["gid"] == "12561856971"
    assert detail["coverPath"] == "/imgs/cover/22oa_b.jpg"

    magnets = mod._parse_magnets(AJAX_HTML)
    assert len(magnets) == 2
    assert magnets[0]["sizeText"] == "1005.11MB"
    assert magnets[0]["sizeBytes"] == 1053934223
    assert magnets[0]["name"] == "demo.mp4"


@pytest.mark.anyio
async def test_javbus_plugin_protocol(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_plugin()

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/uncensored":
            return httpx.Response(200, text=LIST_HTML)
        if path == "/112926-001":
            return httpx.Response(200, text=DETAIL_HTML)
        if path == "/ajax/uncledatoolsbyajax.php":
            assert request.url.params["gid"] == "12561856971"
            assert request.url.params["uc"] == "1"
            assert request.headers.get("X-Requested-With") == "XMLHttpRequest"
            assert request.headers.get("Referer") == "https://www.javbus.com/112926-001"
            return httpx.Response(200, text=AJAX_HTML)
        return httpx.Response(404)

    orig_async_client = httpx.AsyncClient

    def mocked_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return orig_async_client(*args, **kwargs)

    monkeypatch.delenv("AVSPIDER_PROXY_URL", raising=False)
    monkeypatch.delenv("AVSPIDER_JAVBUS_COOKIE", raising=False)
    monkeypatch.setattr(httpx, "AsyncClient", mocked_client)

    config = json.loads((PLUGIN_PATH.parent / "manifest.json").read_text(encoding="utf-8"))["defaultConfig"]
    context = {"proxyUrl": "", "cfBypass": {"userAgent": ""}}

    list_res = await mod.run({"action": "list", "page": 1, "context": context, "pluginConfig": config})
    assert list_res["hasMore"] is True
    assert len(list_res["items"]) == 1

    detail_res = await mod.run(
        {
            "action": "detail",
            "externalId": "112926-001",
            "context": context,
            "pluginConfig": config,
        }
    )
    item = detail_res["items"][0]
    assert item["code"] == "112926-001"
    assert item["actors"] == ["夏目りんか"]
    assert len(item["magnets"]) == 2

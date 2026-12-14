"""相似影片接口测试：同番号优先、标题相似召回、无相似时为空。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from server.app.config import Settings
from server.app.main import create_app
from server.app.services.movie_service import normalize_code, title_similarity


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
        secret_key="test-secret-similar",
        token_ttl_seconds=3600,
        default_admin_user="admin",
        default_admin_password="test-password-123",
        enable_scheduler=False,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client


def _login(client: TestClient) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"username": "admin", "password": "test-password-123"})
    assert resp.status_code == 200
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def _ingest(client: TestClient, headers: dict[str, str], payload: dict[str, Any]) -> int:
    resp = client.post("/api/movies/ingest", json=payload, headers=headers)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["movieId"])


def test_normalize_code_and_title_similarity() -> None:
    assert normalize_code("abc-123") == normalize_code("ABC 123") == "ABC123"
    assert title_similarity("都市物語 第一章", "都市物語 第一章 完全版") > 0.62
    assert title_similarity("都市物語 第一章", "毫不相干的内容") < 0.3


def test_similar_movies_prefer_same_code_then_title(test_client: TestClient) -> None:
    headers = _login(test_client)

    # 同一部影片在平台 A / B 上的两条数据，番号写法不同
    base_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_a",
            "externalId": "a1",
            "title": "都市物語 第一章",
            "code": "ABC-123",
            "studio": "星光映像",
            "actors": ["林夏希"],
            "detailUrl": "https://a.example/detail/1",
        },
    )
    same_code_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_b",
            "externalId": "b1",
            "title": "另一套命名 完全不同的标题",
            "code": "abc 123",
            "detailUrl": "https://b.example/detail/1",
        },
    )
    similar_title_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_b",
            "externalId": "b2",
            "title": "都市物語 第一章 完全版",
            "code": "XYZ-999",
            "detailUrl": "https://b.example/detail/2",
        },
    )
    unrelated_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_b",
            "externalId": "b3",
            "title": "毫不相干的内容",
            "code": "QQQ-000",
            "detailUrl": "https://b.example/detail/3",
        },
    )

    resp = test_client.get(f"/api/movies/{base_id}/similar?limit=10", headers=headers)
    assert resp.status_code == 200
    items = resp.json()["items"]
    ids = [item["id"] for item in items]

    assert same_code_id in ids and similar_title_id in ids
    assert unrelated_id not in ids
    # 同番号必须排第一，并标注 matchType=code
    assert ids[0] == same_code_id
    code_item = items[0]
    assert code_item["matchType"] == "code"
    assert code_item["similarity"] == 1.0
    assert code_item["sourceId"] == "platform_b"

    title_item = next(item for item in items if item["id"] == similar_title_id)
    assert title_item["matchType"] == "title"
    assert title_item["similarity"] >= 0.62
    # 结果里带完整摘要字段，客户端可直接渲染卡片
    assert "hasMagnet" in title_item and "coverUrl" in title_item


def test_similar_movies_match_by_actors_and_tags(test_client: TestClient) -> None:
    """番号和标题都不相似时，仍应通过演员 / 标签召回并标注对应匹配类型。"""
    headers = _login(test_client)

    base_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_a",
            "externalId": "ma1",
            "title": "都市物語 第一章",
            "code": "AAA-001",
            "studio": "星光映像",
            "actors": ["林夏希", "佐藤美咲"],
            "tags": ["制服", "高清"],
            "detailUrl": "https://a.example/detail/ma1",
        },
    )
    actor_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_b",
            "externalId": "mb1",
            "title": "完全无关的另一部作品",
            "code": "BBB-002",
            "actors": ["林夏希", "佐藤美咲"],
            "tags": ["剧情"],
            "detailUrl": "https://b.example/detail/mb1",
        },
    )
    tag_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_c",
            "externalId": "mc1",
            "title": "又一个不相干的标题",
            "code": "CCC-003",
            "tags": ["制服", "剧情"],
            "detailUrl": "https://c.example/detail/mc1",
        },
    )

    resp = test_client.get(f"/api/movies/{base_id}/similar?limit=10", headers=headers)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    ids = [item["id"] for item in items]

    assert ids[0] == actor_id, items
    actor_item = items[0]
    assert actor_item["matchType"] == "actor"
    assert 0.34 <= actor_item["similarity"] <= 1.0

    tag_item = next(item for item in items if item["id"] == tag_id)
    assert tag_item["matchType"] == "tag"
    assert 0.25 <= tag_item["similarity"] <= 1.0


def test_similar_movies_empty_and_not_found(test_client: TestClient) -> None:
    headers = _login(test_client)
    lonely_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_a",
            "externalId": "only-1",
            "title": "唯一一部影片",
            "code": "ONE-001",
            "detailUrl": "https://a.example/detail/only",
        },
    )
    resp = test_client.get(f"/api/movies/{lonely_id}/similar", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["items"] == []

    missing = test_client.get("/api/movies/999999/similar", headers=headers)
    assert missing.status_code == 404


def test_ingest_uppercases_code(test_client: TestClient) -> None:
    """番号统一大写入库（站点写法差异由采集规则里的归一化规则处理）。"""
    headers = _login(test_client)
    movie_id = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_a",
            "externalId": "fc2a",
            "title": "FC2 作品一",
            "code": "fc2-ppv-5015048",
            "detailUrl": "https://a.example/detail/fc2a",
        },
    )
    items = test_client.get("/api/movies", headers=headers).json()["items"]
    stored = next(item for item in items if item["id"] == movie_id)
    assert stored["code"] == "FC2-PPV-5015048"


def test_custom_scrape_logs_keep_latest_fifty(test_client: TestClient) -> None:
    """采集日志：记录解析/入库/跳过/墓碑跳过，每个源只保留最近 50 条。"""
    headers = _login(test_client)
    created = test_client.post(
        "/api/custom-sources",
        json={"name": "日志源", "enabled": True, "definition": {}},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    source_id = created.json()["id"]

    movies = test_client.app.state.container.movies
    for i in range(52):
        movies._record_scrape_log(
            source_id,
            "2026-12-12T00:00:00+00:00",
            status="ok",
            result={
                "listItemCount": 10,
                "savedCount": i,
                "skippedCount": 2,
                "tombstoneSkipped": 3,
                "noMagnetSkipped": 1,
                "detailFailedCount": 0,
                "message": f"第 {i} 次采集",
                "logs": ["示例日志"],
            },
        )

    resp = test_client.get(f"/api/custom-sources/{source_id}/logs?limit=50", headers=headers)
    assert resp.status_code == 200, resp.text
    items = resp.json()["items"]
    # 只保留最近 50 条，且最新一条在最前面
    assert len(items) == 50
    assert items[0]["savedCount"] == 51
    assert items[-1]["savedCount"] == 2
    assert items[0]["tombstoneSkipped"] == 3
    assert items[0]["listItemCount"] == 10
    assert items[0]["logs"] == ["示例日志"]

    # 内置采集源不写日志，也不会出现在这个接口里
    assert test_client.get("/api/custom-sources/builtin_x/logs", headers=headers).status_code == 400


def test_similar_groups_group_same_code_across_sources(test_client: TestClient) -> None:
    headers = _login(test_client)

    a1 = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_a",
            "externalId": "ga1",
            "title": "都市物語 第一章",
            "code": "ABC-123",
            "studio": "星光映像",
            "detailUrl": "https://a.example/detail/ga1",
        },
    )
    b1 = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_b",
            "externalId": "gb1",
            "title": "都市物語 第一章（平台B）",
            "code": "abc 123",
            "detailUrl": "https://b.example/detail/gb1",
        },
    )
    solo = _ingest(
        test_client,
        headers,
        {
            "sourceId": "platform_b",
            "externalId": "gb2",
            "title": "孤零零的影片",
            "code": "QQQ-000",
            "detailUrl": "https://b.example/detail/gb2",
        },
    )

    resp = test_client.get("/api/movies/similar-groups?limit=10", headers=headers)
    assert resp.status_code == 200, resp.text
    groups = resp.json()["groups"]
    assert len(groups) == 1

    group = groups[0]
    assert group["matchType"] == "code"
    ids = [item["id"] for item in group["items"]]
    assert sorted(ids) == sorted([a1, b1])
    assert solo not in ids
    # 卡片需要渲染数据源信息
    assert {item["sourceId"] for item in group["items"]} == {"platform_a", "platform_b"}
    assert all("coverUrl" in item and "title" in item for item in group["items"])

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

"""Custom (user-defined) scraper source CRUD and wizard test endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ..deps import AppContainer, get_container, get_current_user
from ..models import (
    CustomFetchHtmlRequest,
    CustomLintRequest,
    CustomLintResponse,
    CustomScrapeLogsResponse,
    CustomSourcePayload,
    CustomSourceUpdatePayload,
    CustomTestDetailRequest,
    CustomTestListRequest,
    ScrapeFailuresResponse,
    ScrapeLogOverviewResponse,
    ScrapeRetryResponse,
    UserInfo,
)

router = APIRouter(prefix="/api", tags=["custom-sources"])


def _validate_http_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="仅支持 http/https 地址",
        )


@router.get("/custom-sources")
def list_custom_sources(
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"items": container.custom_scraper.list_sources()}


@router.post("/custom-sources", status_code=status.HTTP_201_CREATED)
def create_custom_source(
    payload: CustomSourcePayload,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.custom_scraper.create_source(payload)


@router.put("/custom-sources/{source_id}")
def update_custom_source(
    source_id: str,
    payload: CustomSourceUpdatePayload,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    updated = container.custom_scraper.update_source(source_id, payload)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="采集源不存在")
    return updated


@router.delete("/custom-sources/{source_id}")
async def delete_custom_source(
    source_id: str,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    # 先物理删除该源已采集的影片、磁力、剧照文件与封面/详情快照，再删采集源本身
    deleted_movies = await container.movies.delete_movies_by_source(source_id)
    deleted = container.custom_scraper.delete_source(source_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="采集源不存在")
    return {"ok": True, "deletedMovies": deleted_movies}


@router.delete("/custom-sources/{source_id}/movies")
async def clear_custom_source_movies(
    source_id: str,
    createdFrom: str = Query(default="", description="入库时间起点（ISO，含）"),
    createdTo: str = Query(default="", description="入库时间终点（ISO，不含）"),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    for value in (createdFrom, createdTo):
        if value:
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="入库时间筛选格式不正确",
                ) from exc
    deleted = await container.movies.delete_movies_by_source(
        source_id, created_from=createdFrom, created_to=createdTo
    )
    return {"ok": True, "deleted": deleted}


@router.get("/scrape/logs/overview", response_model=ScrapeLogOverviewResponse)
def scrape_logs_overview(
    since: str = Query(default="", description="开始时间（ISO，含）"),
    until: str = Query(default="", description="结束时间（ISO，不含）"),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ScrapeLogOverviewResponse:
    """跨采集源的日志概览：按规则聚合解析/入库/跳过/失败，并标出异常规则。

    客户端按本地时区算出 today 的起止时间传入，即可得到“今天各规则采集了多少”。
    """
    for value in (since, until):
        if value:
            try:
                datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="时间筛选格式不正确",
                ) from exc
    return ScrapeLogOverviewResponse.model_validate(
        container.movies.scrape_log_overview(since=since, until=until)
    )


@router.get("/custom-sources/{source_id}/logs", response_model=CustomScrapeLogsResponse)
def list_custom_source_logs(
    source_id: str,
    limit: int = Query(default=50, ge=1, le=50),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> CustomScrapeLogsResponse:
    """采集日志：每个源默认返回最近 50 条（含解析数 / 入库数 / 跳过数 / 墓碑跳过数）。"""
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    return CustomScrapeLogsResponse(items=container.movies.list_scrape_logs(source_id, limit=limit))


@router.get("/custom-sources/{source_id}/failures", response_model=ScrapeFailuresResponse)
def list_custom_source_failures(
    source_id: str,
    includeResolved: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=500),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ScrapeFailuresResponse:
    """失败条目队列：详情补抓/入库失败的条目，可单独重试。"""
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    items = container.movies.list_scrape_failures(
        source_id, include_resolved=includeResolved, limit=limit
    )
    unresolved = container.movies.count_scrape_failures(source_id)
    return ScrapeFailuresResponse(items=items, unresolvedCount=unresolved)


@router.post("/custom-sources/{source_id}/failures/retry", response_model=ScrapeRetryResponse)
async def retry_custom_source_failures(
    source_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ScrapeRetryResponse:
    """只重试失败队列里的条目，不用整源重跑。"""
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    try:
        return ScrapeRetryResponse(
            **(await container.movies.retry_scrape_failures(source_id, limit=limit))
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.delete("/custom-sources/{source_id}/failures/{external_id}")
def abandon_custom_source_failure(
    source_id: str,
    external_id: str,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    """放弃单条失败条目：移出失败队列并加入墓碑，后续采集与重试都不再处理。"""
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    if not container.movies.abandon_scrape_failure(source_id, external_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="失败条目不存在")
    return {"ok": True}


@router.delete("/custom-sources/{source_id}/failures", response_model=dict[str, int])
def abandon_all_custom_source_failures(
    source_id: str,
    tombstone: bool = Query(default=True),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, int]:
    """全部放弃失败条目；tombstone=true（默认）同时写墓碑，避免下次采集又回到队列。"""
    if not source_id.startswith("custom_"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的自定义采集源 ID")
    return {"abandoned": container.movies.abandon_all_scrape_failures(source_id, tombstone=tombstone)}


@router.post("/custom-sources/lint", response_model=CustomLintResponse)
def lint_custom_source(
    payload: CustomLintRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> CustomLintResponse:
    """规则自检：保存/测试前先跑一遍静态检查，给出可操作的修改建议。"""
    items = container.custom_scraper.lint_definition(payload.definition)
    has_error = any(item.level == "error" for item in items)
    return CustomLintResponse(ok=not has_error, items=items)


@router.post("/custom-sources/fetch-html")
async def fetch_html(
    payload: CustomFetchHtmlRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    _validate_http_url(payload.url.strip())
    return await container.custom_scraper.fetch_html(payload.url.strip(), payload.definition)


@router.post("/custom-sources/test-list")
async def test_list(
    payload: CustomTestListRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if payload.url.strip():
        _validate_http_url(payload.url.strip())
    return await container.custom_scraper.test_list(
        payload.definition,
        page=payload.page,
        url=payload.url,
    )


@router.post("/custom-sources/test-detail")
async def test_detail(
    payload: CustomTestDetailRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if payload.detailUrl.strip():
        _validate_http_url(payload.detailUrl.strip())
    return await container.custom_scraper.test_detail(
        payload.definition,
        detail_url=payload.detailUrl,
        list_item=payload.listItem,
    )


@router.post("/custom-sources/test-magnet")
async def test_magnet(
    payload: CustomTestDetailRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """Return the raw magnet API response (JSON/HTML) plus resolved variables."""
    if payload.detailUrl.strip():
        _validate_http_url(payload.detailUrl.strip())
    return await container.custom_scraper.test_magnet_request(
        payload.definition,
        detail_url=payload.detailUrl,
        list_item=payload.listItem,
    )

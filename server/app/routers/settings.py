"""Network proxy, Cloudflare bypass, connectivity diagnostics, and plugin endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ..deps import AppContainer, get_container, get_current_user
from ..models import (
    NetworkTestRequest,
    PluginUpdatePayload,
    ScrapeProgressOut,
    ScrapeRunBatchRequest,
    ScrapeRunRequest,
    SiteCookiePayload,
    UserInfo,
)
from ..services.plugin_manager import PluginError

router = APIRouter(prefix="/api", tags=["settings-plugins"])


@router.get("/settings/network")
def get_network_settings(
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return container.network.get_sanitized_settings()


@router.put("/settings/network")
def update_network_settings(
    payload: dict[str, Any],
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return container.network.update_settings(payload)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/cookies")
def list_site_cookies(
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"items": container.site_cookies.list()}


@router.post("/cookies", status_code=status.HTTP_201_CREATED)
def create_site_cookie(
    payload: SiteCookiePayload,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return container.site_cookies.create(payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.put("/cookies/{item_id}")
def update_site_cookie(
    item_id: str,
    payload: SiteCookiePayload,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return container.site_cookies.update(item_id, payload)
    except ValueError as exc:
        code = status.HTTP_404_NOT_FOUND if "不存在" in str(exc) else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=code, detail=str(exc)) from exc


@router.delete("/cookies/{item_id}")
def delete_site_cookie(
    item_id: str,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    if not container.site_cookies.delete(item_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cookie 记录不存在")
    return {"ok": True}


@router.post("/settings/network/test-proxy")
async def test_proxy(
    payload: NetworkTestRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.network.test_proxy(
        proxy_url=payload.proxyUrl,
        test_url=payload.testUrl,
    )


@router.post("/settings/network/test-flaresolverr")
async def test_flaresolverr(
    payload: NetworkTestRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    return await container.network.test_flaresolverr(solver_url=payload.solverUrl)


@router.get("/plugins")
def list_plugins(
    kind: str | None = None,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, list[dict[str, Any]]]:
    return {"items": container.plugins.list_plugins(kind)}


@router.put("/plugins/{kind}/{plugin_id}")
def update_plugin(
    kind: str,
    plugin_id: str,
    payload: PluginUpdatePayload,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    if kind not in ("scraper", "downloader"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="无效的插件类型")
    try:
        return container.plugins.update_plugin(
            kind,
            plugin_id,
            enabled=payload.enabled,
            config=payload.config if payload.config else None,
        )
    except PluginError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/scrape/progress", response_model=ScrapeProgressOut)
def get_scrape_progress(
    sourceId: str | None = Query(default=None),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ScrapeProgressOut:
    """采集实时进度：前端在采集执行期间轮询本接口展示进度条。

    采集接口本身是同步阻塞的，只有通过轮询这个进程内快照才能知道
    “跑到了第几页 / 第几条”，否则只能干等结果。批量采集时聚合快照会带上
    ``sources`` 明细；传 ``sourceId`` 可只取该源的进度。
    """
    return ScrapeProgressOut(**container.movies.get_scrape_progress(sourceId))


@router.post("/scrape/run")
async def run_scrape(
    payload: ScrapeRunRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    try:
        return await container.movies.run_scrape(
            source_id=payload.sourceId,
            action=payload.action,
            category=payload.category,
            keyword=payload.keyword,
            page=payload.page,
            pages=payload.pages,
            external_id=payload.externalId,
            fetch_details=payload.fetchDetails,
            skip_existing=payload.skipExisting,
        )
    except PluginError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"采集执行失败: {exc}") from exc


@router.post("/scrape/run-batch")
async def run_scrape_batch(
    payload: ScrapeRunBatchRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, Any]:
    """批量采集：同站点分组串行、不同站点并行，并发组数由设置控制。"""
    try:
        return await container.movies.run_scrape_batch(
            payload.sourceIds,
            action=payload.action,
            keyword=payload.keyword,
            pages=payload.pages,
            fetch_details=payload.fetchDetails,
            skip_existing=payload.skipExisting,
        )
    except PluginError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"批量采集失败: {exc}") from exc

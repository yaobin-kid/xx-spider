"""Network proxy, Cloudflare bypass, connectivity diagnostics, and plugin endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from ..deps import AppContainer, get_container, get_current_user
from ..models import NetworkTestRequest, PluginUpdatePayload, ScrapeRunRequest, UserInfo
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

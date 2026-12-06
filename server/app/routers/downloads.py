"""One-click download push and history endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ..deps import AppContainer, get_container, get_current_user
from ..models import (
    DownloadHistoryResponse,
    DownloadPurgeResponse,
    DownloadPushRequest,
    DownloadTaskOut,
    UserInfo,
)
from ..services.plugin_manager import PluginError

router = APIRouter(prefix="/api/downloads", tags=["downloads"])


@router.post("/push", response_model=DownloadTaskOut)
async def push_download(
    payload: DownloadPushRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DownloadTaskOut:
    try:
        return await container.downloads.push_download(payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except PluginError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/history", response_model=DownloadHistoryResponse)
def download_history(
    movieId: int | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=30, ge=1, le=100),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DownloadHistoryResponse:
    return container.downloads.list_history(
        movie_id=movieId,
        status=status_filter,
        page=page,
        size=size,
    )


@router.delete("/history/failed", response_model=DownloadPurgeResponse)
def purge_failed_history(
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> DownloadPurgeResponse:
    return DownloadPurgeResponse(deleted=container.downloads.purge_failed())

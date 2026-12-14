"""Movie query, viewed tracking, local cover serving, and browser ingest endpoints."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import HTMLResponse

from ..deps import AppContainer, get_container, get_current_user
from ..models import (
    DownloadPushRequest,
    IngestMovieRequest,
    MarkViewedRequest,
    MovieDetailOut,
    MovieListResponse,
    MovieSummaryOut,
    NormalizeCodesRequest,
    SimilarGroupsResponse,
    SimilarMoviesResponse,
    TombstoneListResponse,
    UserInfo,
)

router = APIRouter(prefix="/api", tags=["movies"])


@router.get("/sources")
def list_sources(
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, list[dict[str, str]]]:
    return {"items": container.movies.list_sources()}


@router.get("/movies", response_model=MovieListResponse)
def list_movies(
    sourceId: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    viewed: str | None = Query(default=None),
    queued: Literal["yes", "no"] | None = Query(
        default=None, description="yes=已加入下载队列，no=未加入"
    ),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=24, ge=1, le=100),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> MovieListResponse:
    return container.movies.list_movies(
        source_id=sourceId,
        keyword=keyword,
        status=status_filter,
        viewed=viewed,
        queued=queued,
        page=page,
        size=size,
    )


@router.get("/movies/similar-groups", response_model=SimilarGroupsResponse)
def list_similar_groups(
    limit: int = Query(default=40, ge=1, le=100),
    minSize: int = Query(default=2, ge=2, le=10),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> SimilarGroupsResponse:
    """相似影片板块：把同番号（多为不同采集源）的影片聚成组。

    必须注册在 /movies/{movie_id} 之前，否则会被当成 movie_id 解析。
    """
    return container.movies.list_similar_groups(limit_groups=limit, min_size=minSize)


@router.post("/movies/normalize-codes")
def normalize_movie_codes(
    payload: NormalizeCodesRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    """按采集规则里的「番号归一化」批量重写存量番号（dryRun 只预览不改）。"""
    return container.movies.normalize_existing_codes(
        source_id=payload.sourceId, dry_run=payload.dryRun
    )


@router.get("/movies/tombstones", response_model=TombstoneListResponse)
def list_movie_tombstones(
    sourceId: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=50, ge=1, le=200),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> TombstoneListResponse:
    """墓碑管理：手动删除过的影片会被记录，采集时自动跳过。

    必须注册在 /movies/{movie_id} 之前，否则 "tombstones" 会被当成影片 ID 解析。
    """
    return TombstoneListResponse(
        **container.movies.list_tombstones(
            source_id=sourceId, keyword=keyword, page=page, size=size
        )
    )


@router.delete("/movies/tombstones")
def clear_movie_tombstones(
    sourceId: str | None = Query(default=None),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, int]:
    """清空墓碑：不传 sourceId 清空全部，传了只清该源。清空后这些条目可被重新采集。"""
    return {"deleted": container.movies.clear_tombstones(sourceId)}


@router.delete("/movies/tombstones/{source_id}/{external_id}")
def delete_movie_tombstone(
    source_id: str,
    external_id: str,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    """移出单条墓碑：之后采集可以重新入库该条目。"""
    if not container.movies.delete_tombstone(source_id, external_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="墓碑记录不存在")
    return {"ok": True}


@router.get("/movies/{movie_id}", response_model=MovieDetailOut)
def get_movie(
    movie_id: int,
    markViewed: bool = Query(default=True),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> MovieDetailOut:
    movie = container.movies.get_movie_detail(movie_id, mark_viewed=markViewed)
    if not movie:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影片不存在")
    return movie


@router.get("/movies/{movie_id}/similar", response_model=SimilarMoviesResponse)
def list_similar_movies(
    movie_id: int,
    limit: int = Query(default=12, ge=1, le=50),
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> SimilarMoviesResponse:
    """跨采集源找相似影片：同番号优先，其次标题相似。"""
    result = container.movies.list_similar(movie_id, limit=limit)
    if not result.items:
        # 影片本身不存在时返回 404，便于客户端区分“确实没有相似影片”
        if container.movies.get_movie_detail(movie_id, mark_viewed=False) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影片不存在")
    return result


@router.post("/movies/{movie_id}/viewed", response_model=MovieSummaryOut)
def mark_movie_viewed(
    movie_id: int,
    payload: MarkViewedRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> MovieSummaryOut:
    movie = container.movies.mark_viewed(movie_id, viewed=payload.viewed)
    if not movie:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影片不存在")
    return movie


@router.delete("/movies/{movie_id}")
async def delete_movie(
    movie_id: int,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, bool]:
    deleted = await container.movies.delete_movie(movie_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影片不存在")
    return {"ok": True}


@router.get("/movies/{movie_id}/cover")
async def get_movie_cover(
    movie_id: int,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> Response:
    try:
        result = await container.movies.get_or_fetch_cover(movie_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"封面拉取失败: {exc}",
        ) from exc
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到封面")
    raw_bytes, ctype = result
    return Response(
        content=raw_bytes,
        media_type=ctype,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/movies/{movie_id}/images/{index}")
async def get_movie_image(
    movie_id: int,
    index: int,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> Response:
    result = await container.movies.get_movie_image(movie_id, index)
    if not result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该详情图")
    raw_bytes, ctype = result
    return Response(
        content=raw_bytes,
        media_type=ctype,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/movies/{movie_id}/detail-page")
async def get_movie_detail_page(
    movie_id: int,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> HTMLResponse:
    try:
        html = await container.movies.get_or_fetch_detail_page(movie_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"详情页拉取失败: {exc}",
        ) from exc
    if html is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到本地详情页快照")
    return HTMLResponse(content=html)


@router.post("/movies/ingest")
async def ingest_movie(
    payload: IngestMovieRequest,
    _: UserInfo = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict[str, object]:
    movie_id = await container.movies.ingest_external_movie(payload)
    task = None
    if payload.pushDownload and payload.magnets:
        task = await container.downloads.push_download(DownloadPushRequest(movieId=movie_id))
    return {"movieId": movie_id, "task": task.model_dump() if task else None}

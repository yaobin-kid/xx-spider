"""Pydantic schemas for Core Server APIs and plugin contracts."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    oldPassword: str = Field(..., min_length=1)
    newPassword: str = Field(..., min_length=6, max_length=256)


class UserInfo(BaseModel):
    id: int
    username: str
    role: str


class LoginResponse(BaseModel):
    token: str
    expiresAt: str
    user: UserInfo


class MagnetOut(BaseModel):
    id: int
    movieId: int
    infoHash: str
    magnetUri: str
    fileName: str
    sizeText: str
    sizeBytes: int
    pushedCount: int
    lastPushedAt: str | None = None
    isRecommended: bool = False


class MovieSummaryOut(BaseModel):
    id: int
    sourceId: str
    externalId: str
    title: str
    code: str = ""
    releaseDate: str = ""
    duration: str = ""
    studio: str = ""
    rating: str = ""
    ratingScore: float = 0.0
    actors: list[str] = Field(default_factory=list)
    detailUrl: str
    coverUrl: str
    hasLocalCover: bool
    hasLocalDetail: bool
    hasMagnet: bool = False
    bestMagnetId: int | None = None
    isViewed: bool = False
    viewedAt: str | None = None
    tags: list[str]
    downloadStatus: str
    magnetCount: int = 0
    createdAt: str
    updatedAt: str


class MovieDetailOut(MovieSummaryOut):
    detailLocalPath: str
    coverLocalPath: str
    magnets: list[MagnetOut] = Field(default_factory=list)


class MovieListResponse(BaseModel):
    items: list[MovieSummaryOut]
    total: int
    page: int
    size: int


class MarkViewedRequest(BaseModel):
    viewed: bool = True


class DownloadPushRequest(BaseModel):
    movieId: int
    magnetId: int | None = None
    magnetUri: str | None = None
    downloaderId: str | None = None
    savePath: str | None = None


class DownloadTaskOut(BaseModel):
    id: str
    movieId: int
    movieTitle: str = ""
    magnetId: int
    infoHash: str
    magnetUri: str = ""
    downloaderId: str
    externalTaskId: str
    status: str
    message: str
    createdAt: str
    updatedAt: str


class DownloadHistoryResponse(BaseModel):
    items: list[DownloadTaskOut]
    total: int
    page: int
    size: int


class DownloadPurgeResponse(BaseModel):
    deleted: int


class CfBypassConfig(BaseModel):
    enabled: bool = False
    solverUrl: str = ""
    cookies: dict[str, str] = Field(default_factory=dict)
    userAgent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    retries: int = 2


class NetworkSettingsPayload(BaseModel):
    proxyUrl: str = ""
    timeoutMs: int = 20000
    cfBypass: CfBypassConfig = Field(default_factory=CfBypassConfig)
    siteProxies: dict[str, str] = Field(default_factory=dict)
    defaultDownloaderId: str = "mock_downloader"
    defaultSavePath: str = "/downloads/media"
    autoScrapeEnabled: bool = True
    autoScrapeTime: str = "03:00"
    autoScrapeSourceId: str = "javdb"
    autoScrapePages: int = 5
    lastAutoScrapeAt: str = ""
    lastAutoScrapeMessage: str = ""


class NetworkTestRequest(BaseModel):
    proxyUrl: str | None = None
    solverUrl: str | None = None
    testUrl: str = "https://www.gstatic.com/generate_204"


class PluginUpdatePayload(BaseModel):
    enabled: bool | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class ScrapeRunRequest(BaseModel):
    sourceId: str
    action: Literal["list", "detail"] = "list"
    category: str = "latest"
    keyword: str = ""
    page: int = 1
    pages: int | None = None
    externalId: str = ""
    fetchDetails: bool = True
    skipExisting: bool = True


class IngestMagnetItem(BaseModel):
    uri: str
    name: str = ""
    sizeText: str = ""
    sizeBytes: int = 0


class IngestMovieRequest(BaseModel):
    sourceId: str = "browser_ingest"
    externalId: str
    title: str
    code: str = ""
    releaseDate: str = ""
    duration: str = ""
    studio: str = ""
    rating: str = ""
    ratingScore: float = 0.0
    actors: list[str] = Field(default_factory=list)
    detailUrl: str = ""
    detailHtml: str = ""
    coverUrl: str = ""
    coverReferer: str = ""
    tags: list[str] = Field(default_factory=list)
    magnets: list[IngestMagnetItem] = Field(default_factory=list)
    pushDownload: bool = False

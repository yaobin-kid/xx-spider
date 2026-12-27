"""FastAPI application container and authentication dependencies."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request, status

from .config import Settings, load_settings
from .db import Database
from .models import UserInfo
from .services.auth_service import AuthError, AuthService
from .services.custom_scraper_service import CustomScraperService
from .services.download_service import DownloadService
from .services.movie_service import MovieService
from .services.network_service import NetworkService
from .services.plugin_manager import PluginManager
from .services.scheduler_service import ScrapeScheduler
from .services.site_cookie_service import SiteCookieService
from .services.storage_service import StorageService


@dataclass
class AppContainer:
    """Holds singleton service instances attached to FastAPI app.state."""

    settings: Settings
    db: Database
    auth: AuthService
    storage: StorageService
    network: NetworkService
    site_cookies: SiteCookieService
    plugins: PluginManager
    custom_scraper: CustomScraperService
    movies: MovieService
    downloads: DownloadService
    scheduler: ScrapeScheduler


def create_container(settings: Settings | None = None) -> AppContainer:
    cfg = settings or load_settings()
    db = Database(cfg.db_path)
    auth = AuthService(db, cfg)
    storage = StorageService(cfg)
    network = NetworkService(db)
    site_cookies = SiteCookieService(db)
    network.site_cookies = site_cookies
    plugins = PluginManager(db, cfg)
    custom_scraper = CustomScraperService(db, network, site_cookies)
    movies = MovieService(db, storage, network, plugins, custom_scraper)
    downloads = DownloadService(db, plugins, network)
    scheduler = ScrapeScheduler(network, movies)
    return AppContainer(
        settings=cfg,
        db=db,
        auth=auth,
        storage=storage,
        network=network,
        site_cookies=site_cookies,
        plugins=plugins,
        custom_scraper=custom_scraper,
        movies=movies,
        downloads=downloads,
        scheduler=scheduler,
    )


def get_container(request: Request) -> AppContainer:
    return request.app.state.container


def get_current_session(
    authorization: str | None = Header(default=None),
    container: AppContainer = Depends(get_container),
) -> tuple[UserInfo, str]:
    """Enforce Bearer token authentication and return (UserInfo, jti)."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="未提供有效的认证令牌",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录令牌为空",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return container.auth.authenticate_token(token)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def get_current_user(
    session: tuple[UserInfo, str] = Depends(get_current_session),
) -> UserInfo:
    return session[0]

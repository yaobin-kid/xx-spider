"""FastAPI application entrypoint for AVSpider Core Server."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .deps import create_container
from .routers import auth, custom_sources, downloads, movies, settings as settings_router


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    container = create_container(custom_settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # 上次进程遗留的 running 日志先收尾，并在后台自动重跑仍启用的规则。
        container.movies.start_interrupted_scrape_recovery()
        if container.settings.enable_scheduler:
            container.scheduler.start()
        try:
            yield
        finally:
            await container.scheduler.stop()
            await container.movies.stop_interrupted_scrape_recovery()

    app = FastAPI(
        title="AVSpider Core Server",
        version="2.0.0",
        description="跨平台私有影视聚合与一键下载系统后端服务",
        lifespan=lifespan,
    )
    app.state.container = container

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": "2.0.0"}

    app.include_router(auth.router)
    app.include_router(movies.router)
    app.include_router(downloads.router)
    app.include_router(settings_router.router)
    app.include_router(custom_sources.router)

    web_dist = container.settings.web_dist_dir
    if web_dist.is_dir() and (web_dist / "index.html").is_file():
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            candidate = (web_dist / full_path).resolve()
            try:
                candidate.relative_to(web_dist.resolve())
                if candidate.is_file():
                    return FileResponse(candidate)
            except ValueError:
                pass
            return FileResponse(Path(web_dist / "index.html"))

    return app


app = create_app()

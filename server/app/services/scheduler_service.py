"""Daily background auto-scraping scheduler."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from .movie_service import MovieService
from .network_service import NetworkService

logger = logging.getLogger(__name__)

# 仅在计划时间后的宽限窗口内触发，避免容器在任意时间启动时立刻重跑一次全量采集
SCHEDULE_GRACE = timedelta(minutes=10)


class ScrapeScheduler:
    """Runs daily automated scraping at configured local HH:MM time."""

    def __init__(self, network: NetworkService, movies: MovieService) -> None:
        self.network = network
        self.movies = movies
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._running_scrape = False

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(), name="avspider-daily-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.check_and_run_once()
            except Exception as exc:
                logger.warning("定时采集检查异常: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=30.0)
            except asyncio.TimeoutError:
                continue

    async def check_and_run_once(self) -> bool:
        """Run scheduled scrape if enabled, past configured HH:MM today, and not yet run today."""
        if self._running_scrape:
            return False
        raw = self.network.get_raw_settings()
        if not raw.get("autoScrapeEnabled", True):
            return False

        target_hhmm = str(raw.get("autoScrapeTime") or "03:00").strip()
        now_local = datetime.now()
        today_str = now_local.strftime("%Y-%m-%d")
        now_hhmm = now_local.strftime("%H:%M")

        last_at = str(raw.get("lastAutoScrapeAt") or "")
        if last_at:
            try:
                last_local = datetime.fromisoformat(last_at).astimezone().strftime("%Y-%m-%d")
                if last_local == today_str:
                    return False
            except Exception:
                pass

        if now_hhmm < target_hhmm:
            return False

        try:
            target_dt = datetime.strptime(f"{today_str} {target_hhmm}", "%Y-%m-%d %H:%M")
        except ValueError:
            return False
        if now_local - target_dt > SCHEDULE_GRACE:
            # 已错过今天的计划窗口，等待明天的计划时间，避免启动即触发重采集
            return False

        source_id = str(raw.get("autoScrapeSourceId") or "").strip()
        pages = max(1, int(raw.get("autoScrapePages") or 5))
        self._running_scrape = True
        try:
            if not source_id:
                # 没指定单一采集源时，按站点分组并行采集全部已启用的自定义源
                res = await self.movies.run_scrape_batch(
                    [],
                    pages=pages,
                    fetch_details=True,
                    skip_existing=True,
                )
                msg = (
                    f"定时并行采集完成({res.get('sourceCount', 0)} 个源/"
                    f"{res.get('groupCount', 0)} 个站点分组): 新增 {res.get('savedCount', 0)} 部，"
                    f"跳过已入库 {res.get('skippedCount', 0)} 部"
                )
                self.network.record_auto_scrape_result(msg)
                logger.info(msg)
                return True
            res = await self.movies.run_scrape(
                source_id=source_id,
                action="list",
                page=1,
                pages=pages,
                fetch_details=True,
                skip_existing=True,
            )
            msg = (
                f"定时采集完成({source_id}, {pages}页): 新增 {res.get('savedCount', 0)} 部，"
                f"跳过已入库 {res.get('skippedCount', 0)} 部，"
                f"无磁力跳过 {res.get('noMagnetSkipped', 0)} 部"
            )
            self.network.record_auto_scrape_result(msg)
            logger.info(msg)
            return True
        except Exception as exc:
            target = source_id or "全部启用源"
            self.network.record_auto_scrape_result(f"定时采集失败({target}): {exc}")
            logger.warning("定时采集失败 %s: %s", target, exc)
            return False
        finally:
            self._running_scrape = False

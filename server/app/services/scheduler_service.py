"""Daily background auto-scraping scheduler."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

from .movie_service import MovieService
from .network_service import NetworkService

logger = logging.getLogger(__name__)


class ScrapeScheduler:
    """Runs daily automated scraping at configured local HH:MM time.

    到点就采集全部已启用的采集规则：同站点串行、不同站点并行，
    每次采集页数由各规则自己的「单次最多页数」决定，不再有全局覆盖参数。
    """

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
        """到点且今天还没跑过，就采集全部已启用规则（错过就补跑，不会跳过当天）。"""
        if self._running_scrape:
            return False
        raw = self.network.get_raw_settings()
        if not raw.get("autoScrapeEnabled", True):
            return False

        target_hhmm = str(raw.get("autoScrapeTime") or "03:00").strip()
        now_local = datetime.now()
        today_str = now_local.strftime("%Y-%m-%d")

        last_at = str(raw.get("lastAutoScrapeAt") or "")
        if last_at:
            try:
                last_local = datetime.fromisoformat(last_at).astimezone().strftime("%Y-%m-%d")
                if last_local == today_str:
                    return False
            except Exception:
                pass

        if now_local.strftime("%H:%M") < target_hhmm:
            return False

        try:
            datetime.strptime(f"{today_str} {target_hhmm}", "%Y-%m-%d %H:%M")
        except ValueError:
            logger.warning("定时采集时间格式无效: %s", target_hhmm)
            return False

        self._running_scrape = True
        logger.info("定时采集触发: 采集全部已启用规则（同站点串行、异站点并行）")
        try:
            res = await self.movies.run_scrape_batch(
                [],
                fetch_details=True,
                skip_existing=True,
            )
            msg = (
                f"定时采集完成({res.get('sourceCount', 0)} 个源/"
                f"{res.get('groupCount', 0)} 个站点分组): 新增 {res.get('savedCount', 0)} 部，"
                f"跳过已入库 {res.get('skippedCount', 0)} 部，"
                f"无磁力跳过 {res.get('noMagnetSkipped', 0)} 部，"
                f"详情失败 {res.get('detailFailedCount', 0)} 部"
            )
            self.network.record_auto_scrape_result(msg)
            logger.info(msg)
            return True
        except Exception as exc:
            self.network.record_auto_scrape_result(f"定时采集失败(全部启用源): {exc}")
            logger.warning("定时采集失败: %s", exc)
            return False
        finally:
            self._running_scrape = False

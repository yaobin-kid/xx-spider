"""One-click download orchestration, deduplication, and task history service."""

from __future__ import annotations

import uuid
from typing import Any

from ..db import Database, utc_now_iso
from ..models import DownloadHistoryResponse, DownloadPushRequest, DownloadTaskOut
from .movie_service import extract_info_hash
from .network_service import NetworkService
from .plugin_manager import PluginError, PluginManager


class DownloadService:
    """Dispatches download tasks to downloader plugins with duplicate prevention."""

    def __init__(
        self,
        db: Database,
        plugins: PluginManager,
        network: NetworkService,
    ) -> None:
        self.db = db
        self.plugins = plugins
        self.network = network

    def _task_row_to_out(self, row: Any) -> DownloadTaskOut:
        return DownloadTaskOut(
            id=row["id"],
            movieId=int(row["movie_id"]),
            movieTitle=row["movie_title"] or "",
            magnetId=int(row["magnet_id"]),
            infoHash=row["info_hash"],
            magnetUri=row["magnet_uri"] or "",
            downloaderId=row["downloader_id"],
            externalTaskId=row["external_task_id"],
            status=row["status"],
            message=row["message"],
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
        )

    async def push_download(self, req: DownloadPushRequest) -> DownloadTaskOut:
        """Push a movie magnet to the active downloader plugin with anti-duplicate check."""
        raw_net = self.network.get_raw_settings()
        preferred_dl = req.downloaderId or raw_net.get("defaultDownloaderId")
        try:
            downloader_id = self.plugins.resolve_downloader_id(preferred_dl)
        except PluginError:
            downloader_id = self.plugins.resolve_downloader_id(None)

        save_path = req.savePath or str(raw_net.get("defaultSavePath") or "/downloads/media")

        with self.db.session() as conn:
            movie = conn.execute(
                "SELECT id, title, download_status FROM movies WHERE id = ?",
                (req.movieId,),
            ).fetchone()
            if not movie:
                raise ValueError(f"影片不存在: {req.movieId}")

            magnet_row = None
            if req.magnetId is not None:
                magnet_row = conn.execute(
                    "SELECT * FROM magnets WHERE id = ? AND movie_id = ?",
                    (req.magnetId, req.movieId),
                ).fetchone()
            elif req.magnetUri:
                info_hash = extract_info_hash(req.magnetUri)
                magnet_row = conn.execute(
                    "SELECT * FROM magnets WHERE movie_id = ? AND info_hash = ?",
                    (req.movieId, info_hash),
                ).fetchone()
                if not magnet_row:
                    cur = conn.execute(
                        """
                        INSERT INTO magnets (movie_id, info_hash, magnet_uri, file_name, size_text, size_bytes)
                        VALUES (?, ?, ?, '', '', 0)
                        """,
                        (req.movieId, info_hash, req.magnetUri.strip()),
                    )
                    magnet_row = conn.execute(
                        "SELECT * FROM magnets WHERE id = ?",
                        (cur.lastrowid,),
                    ).fetchone()
            else:
                magnet_row = conn.execute(
                    "SELECT * FROM magnets WHERE movie_id = ? ORDER BY size_bytes DESC, id ASC LIMIT 1",
                    (req.movieId,),
                ).fetchone()

            if not magnet_row:
                raise ValueError("该影片暂无可用的磁力链接")

            magnet_id = int(magnet_row["id"])
            info_hash = magnet_row["info_hash"]
            magnet_uri = magnet_row["magnet_uri"]
            movie_title = movie["title"]

            # Anti-duplicate guard against already queued/downloading/completed tasks
            existing_task = conn.execute(
                """
                SELECT * FROM download_tasks
                WHERE info_hash = ? AND status IN ('queued', 'downloading', 'completed')
                ORDER BY created_at DESC LIMIT 1
                """,
                (info_hash,),
            ).fetchone()

            now = utc_now_iso()
            task_id = f"task_{uuid.uuid4().hex[:12]}"

            if existing_task:
                dup_msg = f"任务已存在（状态：{existing_task['status']}），已自动防重"
                conn.execute(
                    """
                    INSERT INTO download_tasks (
                        id, movie_id, magnet_id, info_hash, downloader_id,
                        external_task_id, status, message, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'duplicate', ?, ?, ?)
                    """,
                    (
                        task_id,
                        req.movieId,
                        magnet_id,
                        info_hash,
                        existing_task["downloader_id"],
                        existing_task["external_task_id"],
                        dup_msg,
                        now,
                        now,
                    ),
                )
                return DownloadTaskOut(
                    id=task_id,
                    movieId=req.movieId,
                    movieTitle=movie_title,
                    magnetId=magnet_id,
                    infoHash=info_hash,
                    magnetUri=magnet_uri,
                    downloaderId=existing_task["downloader_id"],
                    externalTaskId=existing_task["external_task_id"],
                    status="duplicate",
                    message=dup_msg,
                    createdAt=now,
                    updatedAt=now,
                )

            # Create initial pushing record
            conn.execute(
                """
                INSERT INTO download_tasks (
                    id, movie_id, magnet_id, info_hash, downloader_id,
                    external_task_id, status, message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', 'pushing', '正在推送至下载器...', ?, ?)
                """,
                (task_id, req.movieId, magnet_id, info_hash, downloader_id, now, now),
            )
            conn.execute(
                "UPDATE movies SET download_status = 'pushing', updated_at = ? WHERE id = ?",
                (now, req.movieId),
            )

        # Invoke downloader plugin outside DB lock
        plugin_payload = {
            "taskId": task_id,
            "title": movie_title,
            "magnet": magnet_uri,
            "savePath": save_path,
        }
        try:
            plugin_res = await self.plugins.execute_downloader(downloader_id, plugin_payload)
            status = str(plugin_res.get("status") or ("queued" if plugin_res.get("success") else "failed"))
            ext_task_id = str(plugin_res.get("externalTaskId") or info_hash)
            message = str(plugin_res.get("message") or "已推送至下载器")
        except Exception as exc:
            status = "failed"
            ext_task_id = ""
            message = str(exc)

        done_at = utc_now_iso()
        with self.db.session() as conn:
            conn.execute(
                """
                UPDATE download_tasks
                SET external_task_id = ?, status = ?, message = ?, updated_at = ?
                WHERE id = ?
                """,
                (ext_task_id, status, message, done_at, task_id),
            )
            if status in ("queued", "downloading", "completed"):
                conn.execute(
                    """
                    UPDATE magnets
                    SET pushed_count = pushed_count + 1, last_pushed_at = ?
                    WHERE id = ?
                    """,
                    (done_at, magnet_id),
                )
            movie_status = status if status != "duplicate" else "queued"
            conn.execute(
                "UPDATE movies SET download_status = ?, updated_at = ? WHERE id = ?",
                (movie_status, done_at, req.movieId),
            )

        return DownloadTaskOut(
            id=task_id,
            movieId=req.movieId,
            movieTitle=movie_title,
            magnetId=magnet_id,
            infoHash=info_hash,
            magnetUri=magnet_uri,
            downloaderId=downloader_id,
            externalTaskId=ext_task_id,
            status=status,
            message=message,
            createdAt=now,
            updatedAt=done_at,
        )

    def purge_failed(self) -> int:
        """Delete all failed download tasks and reset related movie statuses."""
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT DISTINCT movie_id FROM download_tasks WHERE status = 'failed'"
            ).fetchall()
            cur = conn.execute("DELETE FROM download_tasks WHERE status = 'failed'")
            deleted = max(int(cur.rowcount or 0), 0)
            now = utc_now_iso()
            for row in rows:
                conn.execute(
                    """
                    UPDATE movies SET download_status = 'not_downloaded', updated_at = ?
                    WHERE id = ? AND download_status = 'failed'
                    """,
                    (now, int(row["movie_id"])),
                )
        return deleted

    def list_history(
        self,
        *,
        movie_id: int | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 30,
    ) -> DownloadHistoryResponse:
        page = max(1, page)
        size = max(1, min(size, 100))
        where: list[str] = []
        params: list[Any] = []
        if movie_id is not None:
            where.append("dt.movie_id = ?")
            params.append(movie_id)
        if status:
            where.append("dt.status = ?")
            params.append(status.strip())
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        offset = (page - 1) * size

        with self.db.session() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM download_tasks dt {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0
            rows = conn.execute(
                f"""
                SELECT dt.*, m.title AS movie_title, mg.magnet_uri AS magnet_uri
                FROM download_tasks dt
                LEFT JOIN movies m ON m.id = dt.movie_id
                LEFT JOIN magnets mg ON mg.id = dt.magnet_id
                {where_sql}
                ORDER BY dt.created_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, size, offset],
            ).fetchall()

        return DownloadHistoryResponse(
            items=[self._task_row_to_out(r) for r in rows],
            total=total,
            page=page,
            size=size,
        )

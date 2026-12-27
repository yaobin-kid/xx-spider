"""Movie persistence, deduplication, viewed tracking, and multi-page scraping."""

from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import json
import logging
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin

from ..db import Database, utc_now_iso
from ..models import (
    IngestMovieRequest,
    MagnetOut,
    MovieDetailOut,
    MovieListResponse,
    MovieSummaryOut,
    SimilarGroupOut,
    SimilarGroupsResponse,
    SimilarMovieOut,
    SimilarMoviesResponse,
)
from .custom_scraper_service import CustomScraperService, site_group_key
from .network_service import NetworkService
from .plugin_manager import PluginError, PluginManager
from .storage_service import StorageService, sniff_image_mime

logger = logging.getLogger(__name__)

BTIH_RE = re.compile(r"xt=urn:btih:([A-Za-z0-9]{32,40})", re.IGNORECASE)
# 新增数据标识窗口：只有最近 24 小时入库的才标 NEW（7 天会让几天前的旧数据一直闪 NEW）
NEW_WINDOW = timedelta(hours=24)

# 批量采集的站点分组并发上限（可被设置里的 scrapeConcurrency 覆盖）
DEFAULT_SCRAPE_CONCURRENCY = 3
MAX_SCRAPE_CONCURRENCY = 10


# 封面按需拉取的控制：短超时、少重试、限制并发，并对失败做短期缓存，
# 避免大量失效封面把连接和事件循环拖住（表现为其它接口卡顿、刷屏 502）。
COVER_TIMEOUT_MS = 15000
COVER_FAIL_TTL = 600.0
COVER_CONCURRENCY = 6

# 采集失败重试：详情页失败重试 2 次（间隔递增），列表页失败重试 1 次
DETAIL_RETRY_TIMES = 2
PAGE_RETRY_TIMES = 1
PAGE_RETRY_DELAY = 2.0


def _is_recent(created_at: str, window: timedelta = NEW_WINDOW) -> bool:
    if not created_at:
        return False
    try:
        created = datetime.fromisoformat(created_at)
    except ValueError:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - created
    # 未来时间说明数据来自时钟不准的环境（或导入时区错乱），不应标记为 NEW
    return timedelta(0) <= delta <= window


def normalize_code(value: str) -> str:
    """番号归一化：去掉分隔符并大写，便于 A-123 / a_123 / A 123 互相匹配。

    这里只做与站点无关的通用处理；``FC2-PPV-123`` 与 ``FC2-123`` 这类站点写法差异
    由采集规则里的「番号归一化规则」（definition.codeNormalize）负责收敛。
    """
    return re.sub(r"[^A-Za-z0-9]", "", value or "").upper()


# SQL 侧的番号归一化表达式，与 :func:`normalize_code` 保持一致
NORMALIZED_CODE_SQL = "REPLACE(REPLACE(REPLACE(UPPER(code), '-', ''), ' ', ''), '_', '')"


_TITLE_STRIP_RE = re.compile(r"[\s\-_—–·,，.。:：;；!！?？'\"“”‘’()（）\[\]【】<>《》/\\|+*~]+")
# 标题相似度阈值：低于它不算相似，避免“同系列不同作品”全被召回
SIMILAR_TITLE_THRESHOLD = 0.62
# 演员 / 标签重合度阈值：标签天然更泛，阈值放低一些
SIMILAR_ACTOR_THRESHOLD = 0.34
SIMILAR_TAG_THRESHOLD = 0.25


def normalize_title(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "").lower()
    return _TITLE_STRIP_RE.sub("", text)


def _title_bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def title_similarity(left: str, right: str) -> float:
    """标题相似度 0~1：编辑距离比例 + 字符二元组重合度，对中文更敏感。"""
    a, b = normalize_title(left), normalize_title(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    seq = difflib.SequenceMatcher(None, a, b).ratio()
    grams_a, grams_b = _title_bigrams(a), _title_bigrams(b)
    overlap = len(grams_a & grams_b) / max(1, len(grams_a | grams_b))
    return 0.6 * seq + 0.4 * overlap


def _json_set(value: Any) -> set[str]:
    """把数据库里的 JSON 数组字段（演员、标签）转成去空的字符串集合。"""
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return set()
    if not isinstance(parsed, list):
        return set()
    return {str(item).strip() for item in parsed if str(item).strip()}


def _overlap_ratio(left: set[str], right: set[str]) -> float:
    """集合重合度（Jaccard），用于演员 / 标签的相似程度。"""
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def extract_info_hash(magnet_uri: str) -> str:
    """Extract and normalize a 40-char lowercase hex InfoHash from a magnet URI."""
    match = BTIH_RE.search(magnet_uri.strip())
    if match:
        token = match.group(1)
        if len(token) == 32:
            try:
                raw = base64.b32decode(token.upper())
                return raw.hex().lower()
            except Exception:
                pass
        return token.lower()
    return hashlib.sha1(magnet_uri.strip().encode("utf-8")).hexdigest().lower()


def pick_best_magnet_id(magnet_rows: list[Any]) -> int | None:
    """Deterministically pick the magnet selected by one-click best download (largest size, then earliest id)."""
    if not magnet_rows:
        return None
    best = max(magnet_rows, key=lambda r: (int(r["size_bytes"] or 0), -int(r["id"])))
    return int(best["id"])


class MovieService:
    """Manages local movie records, deduplication, viewed state, and cover/detail assets."""

    def __init__(
        self,
        db: Database,
        storage: StorageService,
        network: NetworkService,
        plugins: PluginManager,
        custom: CustomScraperService,
    ) -> None:
        self.db = db
        self.storage = storage
        self.network = network
        self.plugins = plugins
        self.custom = custom
        # 正在采集的源集合：同源互斥，不同源允许并行（批量采集按域名分组）
        self._running_sources: set[str] = set()
        self._batch_running = False
        # 采集进度快照：采集接口是同步阻塞的，前端靠轮询这个快照展示“跑到哪了”
        self._scrape_progress: dict[str, Any] = {}
        # 按源拆分的进度快照与展示名，批量并行时各源各自更新
        self._source_progress: dict[str, dict[str, Any]] = {}
        self._source_names: dict[str, str] = {}
        self._source_name_cache: dict[str, str] = {}
        self._source_name_cache_at: float = 0.0
        # 运行中的采集日志行：开始时就落库，进度按节流回写，结束后复用同一行收尾
        self._active_log_ids: dict[str, int] = {}
        self._active_log_at: dict[str, float] = {}
        self._recovery_task: asyncio.Task[Any] | None = None
        self._parallel_meta: dict[str, int] = {}
        # 站点级互斥锁：同一域名的多条采集规则必须严格串行，避免并发触发风控
        self._site_locks: dict[str, asyncio.Lock] = {}
        self._cover_sem = asyncio.Semaphore(COVER_CONCURRENCY)
        self._cover_fail: dict[int, float] = {}

    def _source_name_map(self) -> dict[str, str]:
        """采集源 ID → 展示名映射（含已禁用的自定义源），30 秒内复用缓存。"""
        now = time.monotonic()
        if self._source_name_cache_at and now - self._source_name_cache_at < 30:
            return self._source_name_cache
        names: dict[str, str] = {}
        try:
            for item in self.custom.list_sources():
                sid = str(item.get("id") or "")
                if sid:
                    names[sid] = str(item.get("name") or sid)
        except Exception:  # noqa: BLE001 - 名称映射失败不应影响影片列表
            pass
        try:
            for plugin in self.plugins.list_plugins("scraper"):
                pid = str(plugin.get("id") or "")
                if pid:
                    names[pid] = str((plugin.get("manifest") or {}).get("name") or pid)
        except Exception:  # noqa: BLE001
            pass
        self._source_name_cache = names
        self._source_name_cache_at = now
        return names

    def _row_to_summary(
        self,
        row: Any,
        magnet_count: int = 0,
        best_magnet_id: int | None = None,
        source_names: dict[str, str] | None = None,
    ) -> MovieSummaryOut:
        tags = json.loads(row["tags"] or "[]")
        actors = json.loads(row["actors"] or "[]") if "actors" in row.keys() else []
        viewed_at = row["viewed_at"] if "viewed_at" in row.keys() else None
        names = source_names if source_names is not None else self._source_name_map()
        return MovieSummaryOut(
            id=int(row["id"]),
            sourceId=row["source_id"],
            sourceName=names.get(str(row["source_id"]), str(row["source_id"])),
            externalId=row["external_id"],
            title=row["title"],
            code=row["code"] or "",
            releaseDate=row["release_date"] or "",
            duration=row["duration"] or "",
            studio=row["studio"] or "",
            rating=row["rating"] or "",
            ratingScore=float(row["rating_score"] or 0.0),
            actors=actors,
            detailUrl=row["detail_url"],
            coverUrl=row["cover_url"],
            hasLocalCover=self.storage.has_file(row["cover_local_path"]),
            hasLocalDetail=self.storage.has_file(row["detail_local_path"]),
            hasMagnet=magnet_count > 0,
            bestMagnetId=best_magnet_id,
            isViewed=bool(viewed_at),
            viewedAt=viewed_at,
            tags=tags,
            downloadStatus=row["download_status"],
            magnetCount=magnet_count,
            isNew=_is_recent(row["created_at"]),
            createdAt=row["created_at"],
            updatedAt=row["updated_at"],
        )

    def list_movies(
        self,
        *,
        source_id: str | None = None,
        keyword: str | None = None,
        status: str | None = None,
        viewed: str | None = None,
        queued: str | None = None,
        page: int = 1,
        size: int = 24,
    ) -> MovieListResponse:
        page = max(1, page)
        size = max(1, min(size, 100))
        where_clauses: list[str] = []
        params: list[Any] = []

        if source_id:
            where_clauses.append("m.source_id = ?")
            params.append(source_id.strip())
        if status:
            where_clauses.append("m.download_status = ?")
            params.append(status.strip())
        if viewed == "viewed":
            where_clauses.append("m.viewed_at IS NOT NULL")
        elif viewed == "unviewed":
            where_clauses.append("m.viewed_at IS NULL")
        # 是否已加入下载队列：pushing/queued/downloading/completed 视为已入队，
        # not_downloaded/failed 视为未入队（失败的推送不算在队列里）。
        if queued == "yes":
            where_clauses.append(
                "m.download_status IN ('pushing', 'queued', 'downloading', 'completed')"
            )
        elif queued == "no":
            where_clauses.append("m.download_status IN ('not_downloaded', 'failed')")
        if keyword:
            kw = f"%{keyword.strip()}%"
            where_clauses.append(
                "(m.title LIKE ? OR m.code LIKE ? OR m.actors LIKE ? OR m.tags LIKE ? OR m.external_id LIKE ?)"
            )
            params.extend([kw, kw, kw, kw, kw])

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        offset = (page - 1) * size

        with self.db.session() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM movies m {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            rows = conn.execute(
                f"""
                SELECT m.*,
                       COUNT(mg.id) AS magnet_count,
                       (
                           SELECT mg2.id FROM magnets mg2
                           WHERE mg2.movie_id = m.id
                           ORDER BY mg2.size_bytes DESC, mg2.id ASC
                           LIMIT 1
                       ) AS best_magnet_id
                FROM movies m
                LEFT JOIN magnets mg ON mg.movie_id = m.id
                {where_sql}
                GROUP BY m.id
                ORDER BY m.updated_at DESC, m.id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, size, offset],
            ).fetchall()

        return MovieListResponse(
            items=[
                self._row_to_summary(
                    r,
                    int(r["magnet_count"]),
                    int(r["best_magnet_id"]) if r["best_magnet_id"] is not None else None,
                )
                for r in rows
            ],
            total=total,
            page=page,
            size=size,
        )

    def get_movie_detail(self, movie_id: int, *, mark_viewed: bool = True) -> MovieDetailOut | None:
        with self.db.session() as conn:
            row = conn.execute("SELECT * FROM movies WHERE id = ?", (movie_id,)).fetchone()
            if not row:
                return None
            if mark_viewed and not row["viewed_at"]:
                conn.execute(
                    "UPDATE movies SET viewed_at = ? WHERE id = ?",
                    (utc_now_iso(), movie_id),
                )
                row = conn.execute("SELECT * FROM movies WHERE id = ?", (movie_id,)).fetchone()
            magnet_rows = conn.execute(
                "SELECT * FROM magnets WHERE movie_id = ? ORDER BY size_bytes DESC, id ASC",
                (movie_id,),
            ).fetchall()
            image_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM movie_images WHERE movie_id = ?",
                (movie_id,),
            ).fetchone()
            image_count = int(image_row["cnt"]) if image_row else 0

        best_id = pick_best_magnet_id(magnet_rows)
        magnets = [
            MagnetOut(
                id=int(m["id"]),
                movieId=int(m["movie_id"]),
                infoHash=m["info_hash"],
                magnetUri=m["magnet_uri"],
                fileName=m["file_name"],
                sizeText=m["size_text"],
                sizeBytes=int(m["size_bytes"]),
                pushedCount=int(m["pushed_count"]),
                lastPushedAt=m["last_pushed_at"],
                isRecommended=(int(m["id"]) == best_id),
            )
            for m in magnet_rows
        ]
        summary = self._row_to_summary(row, len(magnets), best_id)
        return MovieDetailOut(
            **summary.model_dump(),
            detailLocalPath=row["detail_local_path"],
            coverLocalPath=row["cover_local_path"],
            imageCount=image_count,
            magnets=magnets,
        )

    def list_similar(self, movie_id: int, *, limit: int = 12) -> SimilarMoviesResponse:
        """跨采集源找相关推荐：按番号、标题、演员、标签多个维度综合打分。

        匹配在 Python 里完成（番号去分隔符、标题做 NFKC 归一 + 相似度），
        个人库数据量有限，这样比在 SQLite 里做正则替换更可靠。
        每个候选取得分最高的维度作为“匹配原因”，其余维度只累计小幅加分。
        """
        limit = max(1, min(limit, 50))
        with self.db.session() as conn:
            base = conn.execute(
                "SELECT id, source_id, external_id, code, title, studio, actors, tags "
                "FROM movies WHERE id = ?",
                (movie_id,),
            ).fetchone()
            if not base:
                return SimilarMoviesResponse(items=[])
            rows = conn.execute(
                "SELECT id, source_id, external_id, code, title, studio, actors, tags "
                "FROM movies WHERE id <> ? ORDER BY updated_at DESC LIMIT 5000",
                (movie_id,),
            ).fetchall()

        base_code = normalize_code(base["code"] or base["external_id"] or "")
        base_actors = _json_set(base["actors"])
        base_tags = _json_set(base["tags"])
        base_studio = (base["studio"] or "").strip()

        scored: list[tuple[float, str, float, int]] = []
        for row in rows:
            candidate_code = normalize_code(row["code"] or row["external_id"] or "")
            # 主匹配维度：得分最高者胜出，similarity 取该维度的原始相似度
            best_score = 0.0
            best_type = ""
            best_similarity = 0.0
            # 次级维度只做小幅加分，避免把“勉强沾边”的片顶到前面
            bonus = 0.0

            if base_code and candidate_code == base_code:
                best_score, best_type, best_similarity = 1.0, "code", 1.0
            elif (
                base_code
                and len(base_code) >= 4
                and candidate_code
                and (base_code in candidate_code or candidate_code in base_code)
            ):
                best_score, best_type, best_similarity = 0.8, "code", 0.8

            title_sim = title_similarity(base["title"] or "", row["title"] or "")
            if title_sim >= SIMILAR_TITLE_THRESHOLD:
                score = 0.45 + 0.45 * title_sim
                if score > best_score:
                    best_score, best_type, best_similarity = score, "title", title_sim
                else:
                    bonus += 0.02 * title_sim

            actor_ratio = _overlap_ratio(base_actors, _json_set(row["actors"]))
            if actor_ratio >= SIMILAR_ACTOR_THRESHOLD:
                score = 0.42 + 0.4 * actor_ratio
                if score > best_score:
                    best_score, best_type, best_similarity = score, "actor", actor_ratio
                else:
                    bonus += 0.02 * actor_ratio

            tag_ratio = _overlap_ratio(base_tags, _json_set(row["tags"]))
            if tag_ratio >= SIMILAR_TAG_THRESHOLD:
                score = 0.3 + 0.4 * tag_ratio
                if score > best_score:
                    best_score, best_type, best_similarity = score, "tag", tag_ratio
                else:
                    bonus += 0.01 * tag_ratio

            # 同片商不作为独立召回维度（同厂牌作品太多、噪声大），只做加分
            if base_studio and base_studio == (row["studio"] or "").strip():
                bonus += 0.03

            if not best_type:
                continue
            scored.append(
                (
                    min(1.2, best_score + bonus),
                    best_type,
                    best_similarity,
                    int(row["id"]),
                )
            )

        scored.sort(key=lambda item: (-item[0], item[3]))
        picked = scored[:limit]
        if not picked:
            return SimilarMoviesResponse(items=[])

        ids = [item[3] for item in picked]
        placeholders = ",".join("?" for _ in ids)
        with self.db.session() as conn:
            summary_rows = conn.execute(
                f"""
                SELECT m.*,
                       COUNT(mg.id) AS magnet_count,
                       (
                           SELECT mg2.id FROM magnets mg2
                           WHERE mg2.movie_id = m.id
                           ORDER BY mg2.size_bytes DESC, mg2.id ASC
                           LIMIT 1
                       ) AS best_magnet_id
                FROM movies m
                LEFT JOIN magnets mg ON mg.movie_id = m.id
                WHERE m.id IN ({placeholders})
                GROUP BY m.id
                """,
                ids,
            ).fetchall()
        by_id = {int(r["id"]): r for r in summary_rows}

        items: list[SimilarMovieOut] = []
        for _, match_type, similarity, mid in picked:
            row = by_id.get(mid)
            if row is None:
                continue
            summary = self._row_to_summary(
                row, int(row["magnet_count"]), row["best_magnet_id"]
            )
            items.append(
                SimilarMovieOut(
                    **summary.model_dump(),
                    matchType=match_type,
                    similarity=round(similarity, 3),
                )
            )
        return SimilarMoviesResponse(items=items)

    def list_similar_groups(
        self, *, limit_groups: int = 40, min_size: int = 2
    ) -> SimilarGroupsResponse:
        """把同一番号（不同采集源）的影片聚成组，供客户端“相似影片”板块浏览。"""
        limit_groups = max(1, min(limit_groups, 100))
        min_size = max(2, min_size)
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, source_id, external_id, code, title, updated_at "
                "FROM movies ORDER BY updated_at DESC LIMIT 5000"
            ).fetchall()

        buckets: dict[str, list[Any]] = {}
        for row in rows:
            key = normalize_code(row["code"] or row["external_id"] or "")
            if len(key) < 3:
                continue
            buckets.setdefault(key, []).append(row)

        picked = [(k, members) for k, members in buckets.items() if len(members) >= min_size]
        picked.sort(
            key=lambda item: max(str(r["updated_at"] or "") for r in item[1]), reverse=True
        )
        picked = picked[:limit_groups]
        if not picked:
            return SimilarGroupsResponse(groups=[], total=0)

        ids = [int(r["id"]) for _, members in picked for r in members]
        placeholders = ",".join("?" for _ in ids)
        with self.db.session() as conn:
            summary_rows = conn.execute(
                f"""
                SELECT m.*,
                       COUNT(mg.id) AS magnet_count,
                       (
                           SELECT mg2.id FROM magnets mg2
                           WHERE mg2.movie_id = m.id
                           ORDER BY mg2.size_bytes DESC, mg2.id ASC
                           LIMIT 1
                       ) AS best_magnet_id
                FROM movies m
                LEFT JOIN magnets mg ON mg.movie_id = m.id
                WHERE m.id IN ({placeholders})
                GROUP BY m.id
                """,
                ids,
            ).fetchall()
        by_id = {int(r["id"]): r for r in summary_rows}

        groups: list[SimilarGroupOut] = []
        for key, members in picked:
            items: list[MovieSummaryOut] = []
            for member in members:
                row = by_id.get(int(member["id"]))
                if row is None:
                    continue
                items.append(
                    self._row_to_summary(row, int(row["magnet_count"]), row["best_magnet_id"])
                )
            if len(items) < min_size:
                continue
            first = members[0]
            groups.append(
                SimilarGroupOut(
                    key=key,
                    matchType="code",
                    code=str(first["code"] or key),
                    title=str(first["title"] or ""),
                    items=items,
                )
            )
        return SimilarGroupsResponse(groups=groups, total=len(groups))

    def mark_viewed(self, movie_id: int, viewed: bool = True) -> MovieSummaryOut | None:
        with self.db.session() as conn:
            row = conn.execute("SELECT id FROM movies WHERE id = ?", (movie_id,)).fetchone()
            if not row:
                return None
            conn.execute(
                "UPDATE movies SET viewed_at = ? WHERE id = ?",
                (utc_now_iso() if viewed else None, movie_id),
            )
        detail = self.get_movie_detail(movie_id, mark_viewed=False)
        return detail

    @staticmethod
    @staticmethod
    def normalize_code(code: str) -> str:
        """番号归一化：与模块级 normalize_code 保持一致。"""
        return normalize_code(code)

    def _is_tombstoned(self, source_id: str, external_id: str, code: str = "") -> bool:
        """是否命中墓碑：同源外部 ID 命中，或任意源同番号命中（番号最准确）。"""
        norm_code = self.normalize_code(code)
        with self.db.session() as conn:
            if norm_code:
                row = conn.execute(
                    f"""
                    SELECT 1 FROM deleted_movies
                    WHERE {NORMALIZED_CODE_SQL} = ?
                    LIMIT 1
                    """,
                    (norm_code,),
                ).fetchone()
                if row:
                    return True
            row = conn.execute(
                "SELECT 1 FROM deleted_movies WHERE source_id = ? AND external_id = ?",
                (source_id, external_id),
            ).fetchone()
        return bool(row)

    def _is_existing_complete(self, source_id: str, external_id: str, code: str = "") -> bool:
        """是否已入库：同源外部 ID 或任意源同番号命中即视为已存在（番号最准确）。"""
        norm_code = self.normalize_code(code)
        with self.db.session() as conn:
            row = conn.execute(
                """
                SELECT m.id, COUNT(mg.id) AS mag_cnt
                FROM movies m
                LEFT JOIN magnets mg ON mg.movie_id = m.id
                WHERE m.source_id = ? AND m.external_id = ?
                GROUP BY m.id
                """,
                (source_id, external_id),
            ).fetchone()
            if row and int(row["mag_cnt"]) > 0:
                return True
            if norm_code:
                row = conn.execute(
                    f"""
                    SELECT 1 FROM movies
                    WHERE {NORMALIZED_CODE_SQL} = ?
                    LIMIT 1
                    """,
                    (norm_code,),
                ).fetchone()
                if row:
                    return True
        return False

    async def save_scraped_item(
        self, source_id: str, item: dict[str, Any], allow_code_duplicate: bool = False
    ) -> int:
        """Persist or incrementally update a single movie item and its local assets.

        ``allow_code_duplicate`` 仅供手工导入（/api/movies/ingest）使用：采集入库时
        同番号跨源必须跳过，手工导入则允许写入同番号数据（相似影片等场景需要）。
        """
        external_id = str(item.get("externalId") or "").strip()
        title = str(item.get("title") or "").strip()
        if not external_id or not title:
            raise ValueError("影片缺少 externalId 或 title")

        # 番号统一大写入库：显示和判重都用同一份写法
        code = str(item.get("code") or "").strip().upper()
        release_date = str(item.get("releaseDate") or "").strip()
        duration = str(item.get("duration") or "").strip()
        studio = str(item.get("studio") or "").strip()
        rating = str(item.get("rating") or "").strip()
        try:
            rating_score = float(item.get("ratingScore") or 0.0)
        except (TypeError, ValueError):
            rating_score = 0.0
        actors = [str(a).strip() for a in (item.get("actors") or []) if str(a).strip()]

        detail_url = str(item.get("detailUrl") or "").strip()
        detail_html = str(item.get("detailHtml") or "")
        cover_url = str(item.get("coverUrl") or "").strip()
        cover_referer = str(item.get("coverReferer") or detail_url or "").strip()
        gallery_urls = self._normalize_gallery_urls(
            item.get("galleryUrls"), base_url=detail_url or cover_referer
        )
        tags = [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()]
        now = utc_now_iso()

        detail_local_path = ""
        if detail_html.strip():
            detail_local_path = self.storage.save_detail_html(
                source_id=source_id,
                external_id=external_id,
                html_content=detail_html,
            )

        with self.db.session() as conn:
            existing = conn.execute(
                "SELECT * FROM movies WHERE source_id = ? AND external_id = ?",
                (source_id, external_id),
            ).fetchone()

            # 入库前在同一个事务里再按番号查一次重：并行采集时避免两个源同时写入同一番号
            if not existing and not allow_code_duplicate:
                norm_code = self.normalize_code(code)
                if norm_code:
                    conflict = conn.execute(
                        f"""
                        SELECT id FROM movies
                        WHERE {NORMALIZED_CODE_SQL} = ?
                        LIMIT 1
                        """,
                        (norm_code,),
                    ).fetchone()
                    if conflict:
                        return 0

            if existing:
                movie_id = int(existing["id"])
                final_detail_path = detail_local_path or existing["detail_local_path"]
                final_cover_path = existing["cover_local_path"]
                conn.execute(
                    """
                    UPDATE movies
                    SET title = ?,
                        code = COALESCE(NULLIF(?, ''), code),
                        release_date = COALESCE(NULLIF(?, ''), release_date),
                        duration = COALESCE(NULLIF(?, ''), duration),
                        studio = COALESCE(NULLIF(?, ''), studio),
                        rating = COALESCE(NULLIF(?, ''), rating),
                        rating_score = CASE WHEN ? > 0 THEN ? ELSE rating_score END,
                        actors = CASE WHEN ? != '[]' THEN ? ELSE actors END,
                        detail_url = COALESCE(NULLIF(?, ''), detail_url),
                        detail_local_path = ?,
                        cover_url = COALESCE(NULLIF(?, ''), cover_url),
                        cover_referer = COALESCE(NULLIF(?, ''), cover_referer),
                        tags = CASE WHEN ? != '[]' THEN ? ELSE tags END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        title,
                        code,
                        release_date,
                        duration,
                        studio,
                        rating,
                        rating_score,
                        rating_score,
                        json.dumps(actors, ensure_ascii=False),
                        json.dumps(actors, ensure_ascii=False),
                        detail_url,
                        final_detail_path,
                        cover_url,
                        cover_referer,
                        json.dumps(tags, ensure_ascii=False),
                        json.dumps(tags, ensure_ascii=False),
                        now,
                        movie_id,
                    ),
                )
            else:
                final_cover_path = ""
                cursor = conn.execute(
                    """
                    INSERT INTO movies (
                        source_id, external_id, title, code, release_date, duration,
                        studio, rating, rating_score, actors,
                        detail_url, detail_local_path, cover_url, cover_referer,
                        cover_local_path, tags, download_status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, 'not_downloaded', ?, ?)
                    """,
                    (
                        source_id,
                        external_id,
                        title,
                        code,
                        release_date,
                        duration,
                        studio,
                        rating,
                        rating_score,
                        json.dumps(actors, ensure_ascii=False),
                        detail_url,
                        detail_local_path,
                        cover_url,
                        cover_referer,
                        json.dumps(tags, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                movie_id = int(cursor.lastrowid)

            existing_image_urls = [
                str(r["image_url"])
                for r in conn.execute(
                    "SELECT image_url FROM movie_images WHERE movie_id = ? ORDER BY idx",
                    (movie_id,),
                ).fetchall()
            ]

            for mag in item.get("magnets") or []:
                uri = str(mag.get("uri") or "").strip()
                if not uri:
                    continue
                info_hash = extract_info_hash(uri)
                conn.execute(
                    """
                    INSERT INTO magnets (
                        movie_id, info_hash, magnet_uri, file_name, size_text, size_bytes
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(movie_id, info_hash) DO UPDATE SET
                        magnet_uri = excluded.magnet_uri,
                        file_name = COALESCE(NULLIF(excluded.file_name, ''), magnets.file_name),
                        size_text = COALESCE(NULLIF(excluded.size_text, ''), magnets.size_text),
                        size_bytes = CASE
                            WHEN excluded.size_bytes > 0 THEN excluded.size_bytes
                            ELSE magnets.size_bytes
                        END
                    """,
                    (
                        movie_id,
                        info_hash,
                        uri,
                        str(mag.get("name") or ""),
                        str(mag.get("sizeText") or ""),
                        int(mag.get("sizeBytes") or 0),
                    ),
                )

        # Best-effort local cover caching (tolerate remote failures)
        if cover_url and not self.storage.has_file(final_cover_path):
            try:
                await self._download_and_save_cover(
                    movie_id=movie_id,
                    source_id=source_id,
                    external_id=external_id,
                    cover_url=cover_url,
                    cover_referer=cover_referer,
                )
            except Exception as exc:
                logger.warning("封面落盘失败 movie_id=%s: %s", movie_id, exc)
                # 详情封面下载失败时回退到列表页封面，避免详情页无图
                if (
                    existing
                    and existing["cover_local_path"]
                    and existing["cover_url"]
                    and existing["cover_url"] != cover_url
                ):
                    with self.db.session() as conn:
                        conn.execute(
                            "UPDATE movies SET cover_url = ?, cover_referer = ? WHERE id = ?",
                            (existing["cover_url"], existing["cover_referer"], movie_id),
                        )

        if gallery_urls and gallery_urls != existing_image_urls:
            await self._save_gallery_images(
                movie_id=movie_id,
                source_id=source_id,
                external_id=external_id,
                gallery_urls=gallery_urls,
                referer=detail_url or cover_referer,
            )

        return movie_id

    @staticmethod
    def _normalize_gallery_urls(raw: Any, *, base_url: str = "") -> list[str]:
        """Normalize, absolutize and dedupe detail gallery image URLs."""
        result: list[str] = []
        for value in raw or []:
            url = str(value or "").strip()
            if not url:
                continue
            if url.startswith("//"):
                url = f"https:{url}"
            elif base_url:
                url = urljoin(base_url, url)
            if not url.startswith(("http://", "https://")):
                continue
            if url not in result:
                result.append(url)
        return result[:24]

    async def _save_gallery_images(
        self,
        *,
        movie_id: int,
        source_id: str,
        external_id: str,
        gallery_urls: list[str],
        referer: str,
    ) -> None:
        rows: list[tuple[Any, ...]] = []
        for url in gallery_urls:
            try:
                raw_bytes, ctype = await self.network.fetch_bytes(
                    url, source_id=source_id, referer=referer or url
                )
                if not raw_bytes:
                    continue
                mime = sniff_image_mime(raw_bytes) or str(ctype or "")
                if not mime.startswith("image/"):
                    logger.warning("详情图不是图片，跳过 url=%s content-type=%s", url, ctype)
                    continue
                rel_path = self.storage.save_gallery_bytes(
                    source_id=source_id,
                    external_id=external_id,
                    index=len(rows),
                    data=raw_bytes,
                    content_type=mime,
                    image_url=url,
                )
                rows.append(
                    (
                        movie_id,
                        len(rows),
                        rel_path,
                        url,
                        mime,
                        utc_now_iso(),
                    )
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("详情图落盘失败 movie_id=%s url=%s: %s", movie_id, url, exc)
        if not rows:
            return
        with self.db.session() as conn:
            conn.execute("DELETE FROM movie_images WHERE movie_id = ?", (movie_id,))
            conn.executemany(
                """
                INSERT INTO movie_images
                    (movie_id, idx, local_path, image_url, content_type, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )

    async def get_movie_image(self, movie_id: int, index: int) -> tuple[bytes, str] | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT local_path, content_type FROM movie_images WHERE movie_id = ? AND idx = ?",
                (movie_id, index),
            ).fetchone()
        if not row:
            return None
        cached = self.storage.read_cover(row["local_path"])
        if not cached:
            return None
        stored = str(row["content_type"] or "")
        return cached[0], (stored if stored.startswith("image/") else cached[1])

    async def _download_and_save_cover(
        self,
        *,
        movie_id: int,
        source_id: str,
        external_id: str,
        cover_url: str,
        cover_referer: str,
    ) -> tuple[bytes, str]:
        if cover_url.startswith("data:image/"):
            header, b64_data = cover_url.split(",", 1)
            ctype = header.split(";")[0].replace("data:", "")
            raw_bytes = base64.b64decode(b64_data)
        else:
            raw_bytes, ctype = await self.network.fetch_bytes(
                cover_url,
                source_id=source_id,
                referer=cover_referer,
                timeout_ms=COVER_TIMEOUT_MS,
                retries=1,
            )
        if not raw_bytes:
            raise RuntimeError("封面内容为空")
        # 不少图床返回 application/octet-stream，按字节特征校正真实类型
        mime = sniff_image_mime(raw_bytes) or str(ctype or "")
        if not mime.startswith("image/"):
            raise RuntimeError(f"封面返回的不是图片（content-type={ctype or '未知'}）")
        ctype = mime
        rel_path = self.storage.save_cover_bytes(
            source_id=source_id,
            external_id=external_id,
            data=raw_bytes,
            content_type=ctype,
            cover_url=cover_url,
        )
        with self.db.session() as conn:
            conn.execute(
                "UPDATE movies SET cover_local_path = ?, updated_at = ? WHERE id = ?",
                (rel_path, utc_now_iso(), movie_id),
            )
        return raw_bytes, ctype or "image/jpeg"

    async def get_or_fetch_cover(self, movie_id: int) -> tuple[bytes, str] | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT id, source_id, external_id, cover_url, cover_referer, cover_local_path FROM movies WHERE id = ?",
                (movie_id,),
            ).fetchone()
        if not row:
            return None
        cached = self.storage.read_cover(row["cover_local_path"])
        if cached:
            return cached
        if not row["cover_url"]:
            return None
        # 失败短期缓存：短时间内重复请求直接返回 404，不再重复外网拉取
        failed_at = self._cover_fail.get(movie_id)
        if failed_at is not None and time.monotonic() - failed_at < COVER_FAIL_TTL:
            return None
        try:
            async with self._cover_sem:
                result = await self._download_and_save_cover(
                    movie_id=int(row["id"]),
                    source_id=row["source_id"],
                    external_id=row["external_id"],
                    cover_url=row["cover_url"],
                    cover_referer=row["cover_referer"],
                )
        except Exception as exc:  # noqa: BLE001 - 单张封面失败不应影响其它接口
            logger.warning("封面拉取失败 movie=%s url=%s: %s", movie_id, row["cover_url"], exc)
            self._cover_fail[movie_id] = time.monotonic()
            return None
        self._cover_fail.pop(movie_id, None)
        return result

    async def get_or_fetch_detail_page(self, movie_id: int) -> str | None:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT id, source_id, external_id, detail_url, detail_local_path FROM movies WHERE id = ?",
                (movie_id,),
            ).fetchone()
        if not row:
            return None
        cached = self.storage.read_detail_html(row["detail_local_path"])
        if cached is not None:
            return cached
        if not row["detail_url"]:
            return None
        html = await self.network.fetch_text(row["detail_url"], source_id=row["source_id"])
        rel_path = self.storage.save_detail_html(
            source_id=row["source_id"],
            external_id=row["external_id"],
            html_content=html,
        )
        with self.db.session() as conn:
            conn.execute(
                "UPDATE movies SET detail_local_path = ?, updated_at = ? WHERE id = ?",
                (rel_path, utc_now_iso(), movie_id),
            )
        return html

    def _source_display_name(self, source_id: str) -> str:
        """采集源展示名：自定义源取用户配置的名字，插件源直接用 ID。"""
        if not source_id.startswith("custom_"):
            return source_id
        cached = self._source_names.get(source_id)
        if cached:
            return cached
        source = self.custom.get_source(source_id)
        name = str((source or {}).get("name") or source_id)
        self._source_names[source_id] = name
        return name

    @staticmethod
    def _new_progress(source_id: str, source_name: str = "") -> dict[str, Any]:
        return {
            "running": False,
            "sourceId": source_id,
            "sourceName": source_name,
            "status": "idle",
            "page": 0,
            "totalPages": 0,
            "processed": 0,
            "totalItems": 0,
            "savedCount": 0,
            "skippedCount": 0,
            "failedCount": 0,
            "currentTitle": "",
            "message": "",
            "startedAt": "",
            "finishedAt": "",
        }

    async def run_scrape(self, **kwargs: Any) -> dict[str, Any]:
        """Run a scraper. 同站点严格串行（站点级锁），不同站点可并行。"""
        from_batch = bool(kwargs.pop("_from_batch", False))
        if self._batch_running and not from_batch:
            raise RuntimeError("批量采集正在执行，请稍后再试")
        source_id = str(kwargs.get("source_id") or "")
        # 同一个域名的多条采集规则必须排队执行：这里兜住所有入口（手动单源、批量、定时）
        async with self._site_lock(source_id):
            return await self._run_scrape_task(**kwargs)

    async def _run_scrape_task(self, **kwargs: Any) -> dict[str, Any]:
        source_id = str(kwargs.get("source_id") or "")
        if source_id in self._running_sources:
            raise RuntimeError("该采集源正在采集，请稍后再试")
        if not self._running_sources and not self._batch_running:
            # 新一轮采集从干净状态开始，避免把上一次的源快照混进聚合进度
            self._source_progress.clear()
            self._parallel_meta = {}
        self._running_sources.add(source_id)
        started_at = utc_now_iso()
        # 先落一条 running 日志：并行采集时日志页也能立刻看到这个源在跑
        log_id = self._start_scrape_log(source_id, started_at)
        self._source_progress[source_id] = {
            **self._new_progress(source_id, self._source_display_name(source_id)),
            "running": True,
            "status": "running",
            "message": "正在启动采集…",
            "startedAt": started_at,
        }
        self._sync_aggregate()
        try:
            result = await self._run_scrape_impl(**kwargs)
        except Exception as exc:
            self._record_scrape_log(
                source_id, started_at, status="error", message=str(exc), log_id=log_id
            )
            self._update_progress(
                source_id,
                running=False,
                status="error",
                finishedAt=utc_now_iso(),
                message=f"采集失败：{exc}",
            )
            raise
        finally:
            self._running_sources.discard(source_id)
        self._record_scrape_log(source_id, started_at, status="ok", result=result, log_id=log_id)
        self._update_progress(
            source_id,
            running=False,
            status="ok",
            finishedAt=utc_now_iso(),
            message=str(result.get("message") or "采集完成"),
            savedCount=int(result.get("savedCount") or 0),
            skippedCount=int(result.get("skippedCount") or 0),
            failedCount=int(result.get("detailFailedCount") or 0),
        )
        return result

    async def run_scrape_batch(
        self,
        source_ids: list[str] | None = None,
        *,
        action: str = "list",
        keyword: str = "",
        pages: int | None = None,
        fetch_details: bool = True,
        skip_existing: bool = True,
    ) -> dict[str, Any]:
        """批量采集：按站点根地址分组，同站点串行、不同站点并行。

        ``source_ids`` 为空时取全部已启用的自定义采集源。并行组数由设置里的
        ``scrapeConcurrency`` 限制，避免一次把所有站点都打满。
        """
        if self._batch_running:
            raise RuntimeError("已有批量采集任务正在执行，请稍后再试")
        ids = self._resolve_batch_source_ids(source_ids or [])
        if not ids:
            raise ValueError("没有可采集的源，请先创建并启用自定义采集源")
        busy = [sid for sid in ids if sid in self._running_sources]
        if busy:
            raise RuntimeError(f"采集源 {busy[0]} 正在采集，请稍后再试")

        groups = self._group_sources_by_site(ids)
        concurrency = self._scrape_concurrency()
        self._batch_running = True
        self._source_progress.clear()
        self._parallel_meta = {"groupCount": len(groups)}
        self._scrape_progress = {
            **self._new_progress(""),
            "running": True,
            "status": "running",
            "sourceCount": len(ids),
            "groupCount": len(groups),
            "message": f"准备并行采集 {len(ids)} 个源（{len(groups)} 个站点分组，并发 {concurrency}）",
            "startedAt": utc_now_iso(),
        }

        sem = asyncio.Semaphore(concurrency)
        results: list[dict[str, Any]] = []

        def collect(item: dict[str, Any]) -> None:
            results.append(item)

        try:
            await asyncio.gather(
                *(
                    self._run_source_group(
                        group_key,
                        group_ids,
                        sem,
                        action=action,
                        keyword=keyword,
                        pages=pages,
                        fetch_details=fetch_details,
                        skip_existing=skip_existing,
                        on_result=collect,
                    )
                    for group_key, group_ids in groups.items()
                )
            )
        finally:
            self._batch_running = False

        succeeded = len([r for r in results if r.get("ok")])
        failed = len(results) - succeeded
        saved = sum(int(r.get("savedCount") or 0) for r in results)
        skipped = sum(int(r.get("skippedCount") or 0) for r in results)
        failed_items = sum(int(r.get("failedCount") or 0) for r in results)
        no_magnet = sum(int(r.get("noMagnetSkipped") or 0) for r in results)
        message = (
            f"并行采集完成：{len(results)}/{len(ids)} 个源（{len(groups)} 个站点分组，并发 {concurrency}），"
            f"入库 {saved} 条，跳过 {skipped} 条"
        )
        if failed:
            message += f"，{failed} 个源采集失败"
        self._sync_aggregate()
        return {
            "sourceCount": len(ids),
            "groupCount": len(groups),
            "concurrency": concurrency,
            "succeeded": succeeded,
            "failed": failed,
            "savedCount": saved,
            "skippedCount": skipped,
            "failedCount": failed_items,
            "noMagnetSkipped": no_magnet,
            "detailFailedCount": failed_items,
            "message": message,
            "items": results,
        }

    async def _run_source_group(
        self,
        group_key: str,
        source_ids: list[str],
        sem: asyncio.Semaphore,
        *,
        action: str,
        keyword: str,
        pages: int | None,
        fetch_details: bool,
        skip_existing: bool,
        on_result: Any,
    ) -> None:
        """同站点分组内的源串行执行，组间并行度由信号量控制。"""
        async with sem:
            for sid in source_ids:
                item: dict[str, Any] = {
                    "sourceId": sid,
                    "sourceName": self._source_display_name(sid),
                    "group": group_key,
                }
                try:
                    res = await self.run_scrape(
                        source_id=sid,
                        action=action,
                        keyword=keyword,
                        page=1,
                        pages=pages,
                        fetch_details=fetch_details,
                        skip_existing=skip_existing,
                        _from_batch=True,
                    )
                    item.update(
                        ok=True,
                        savedCount=int(res.get("savedCount") or 0),
                        skippedCount=int(res.get("skippedCount") or 0),
                        failedCount=int(res.get("detailFailedCount") or 0),
                        noMagnetSkipped=int(res.get("noMagnetSkipped") or 0),
                        message=str(res.get("message") or ""),
                    )
                except Exception as exc:  # noqa: BLE001 - 单源失败不影响其他分组
                    item.update(ok=False, savedCount=0, skippedCount=0, failedCount=0, error=str(exc),
                                message=f"采集失败：{exc}")
                on_result(item)

    def _resolve_batch_source_ids(self, source_ids: list[str]) -> list[str]:
        """批量采集的源列表：显式传入优先，否则取全部已启用的自定义源。"""
        wanted = [str(sid).strip() for sid in source_ids if str(sid).strip()]
        if not wanted:
            wanted = [str(s.get("id") or "") for s in self.custom.list_source_summaries()]
        resolved: list[str] = []
        for sid in wanted:
            if sid and sid not in resolved:
                resolved.append(sid)
        return resolved

    def _source_site_key(self, source_id: str) -> str:
        """取采集源的站点分组键：优先 baseUrl，其次列表地址，兜底用源 ID。"""
        try:
            definition = self.custom.ensure_definition(source_id)
        except ValueError:
            return source_id
        for candidate in (
            definition.baseUrl,
            definition.list.urlTemplate,
            definition.list.firstPageUrl,
        ):
            key = site_group_key(candidate)
            if key:
                return key
        return source_id

    def _group_sources_by_site(self, source_ids: list[str]) -> dict[str, list[str]]:
        groups: dict[str, list[str]] = {}
        for sid in source_ids:
            groups.setdefault(self._source_site_key(sid), []).append(sid)
        return groups

    def _site_lock(self, source_id: str) -> asyncio.Lock:
        """取站点级互斥锁：同域名的采集任务无论从哪个入口触发都排队执行。"""
        key = self._source_site_key(source_id)
        lock = self._site_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._site_locks[key] = lock
        return lock

    def _scrape_concurrency(self) -> int:
        """读取设置里的并行组数上限（1~10，默认 3）。"""
        try:
            value = int(self.network.get_raw_settings().get("scrapeConcurrency") or DEFAULT_SCRAPE_CONCURRENCY)
        except (TypeError, ValueError):
            value = DEFAULT_SCRAPE_CONCURRENCY
        return max(1, min(value, MAX_SCRAPE_CONCURRENCY))

    def _update_progress(self, source_id: str = "", **fields: Any) -> None:
        """更新采集进度：按源保存快照，再同步一份聚合快照给前端轮询。"""
        if not source_id:
            self._scrape_progress.update(fields)
            return
        snapshot = self._source_progress.setdefault(
            source_id, self._new_progress(source_id, self._source_display_name(source_id))
        )
        snapshot.update(fields)
        self._sync_aggregate()
        self._touch_running_log(source_id)

    def _sync_aggregate(self) -> None:
        self._scrape_progress = self._aggregate_progress()

    def _aggregate_progress(self) -> dict[str, Any]:
        """把各源快照聚合成单条进度：只有一个源时与原单源行为完全一致。"""
        snapshots = [dict(s) for s in self._source_progress.values()]
        if not snapshots:
            return {}
        running = [s for s in snapshots if s.get("running")]
        finished_count = len(snapshots) - len(running)
        if len(snapshots) == 1:
            aggregate: dict[str, Any] = snapshots[0]
        else:
            aggregate = {
                "running": bool(running),
                "sourceId": "",
                "sourceName": "",
                "status": "running" if running else str(snapshots[-1].get("status") or "idle"),
                "page": max(int(s.get("page") or 0) for s in snapshots),
                "totalPages": max(int(s.get("totalPages") or 0) for s in snapshots),
                "processed": sum(int(s.get("processed") or 0) for s in snapshots),
                "totalItems": sum(int(s.get("totalItems") or 0) for s in snapshots),
                "savedCount": sum(int(s.get("savedCount") or 0) for s in snapshots),
                "skippedCount": sum(int(s.get("skippedCount") or 0) for s in snapshots),
                "failedCount": sum(int(s.get("failedCount") or 0) for s in snapshots),
                "currentTitle": "",
                "message": "",
                "startedAt": min((str(s.get("startedAt") or "") for s in snapshots), default=""),
                "finishedAt": (
                    "" if running else max((str(s.get("finishedAt") or "") for s in snapshots), default="")
                ),
            }
        group_count = int(self._parallel_meta.get("groupCount") or 0)
        aggregate["sourceCount"] = len(snapshots)
        aggregate["finishedCount"] = finished_count
        aggregate["groupCount"] = group_count
        if len(snapshots) > 1:
            aggregate["message"] = (
                f"并行采集 {len(snapshots)} 个源"
                + (f"（{group_count} 个站点分组）" if group_count else "")
                + f"：进行中 {len(running)} 个，已完成 {finished_count} 个"
            )
        aggregate["sources"] = [
            {
                "sourceId": s.get("sourceId", ""),
                "sourceName": s.get("sourceName", ""),
                "running": bool(s.get("running")),
                "status": s.get("status", "idle"),
                "page": int(s.get("page") or 0),
                "totalPages": int(s.get("totalPages") or 0),
                "processed": int(s.get("processed") or 0),
                "totalItems": int(s.get("totalItems") or 0),
                "savedCount": int(s.get("savedCount") or 0),
                "skippedCount": int(s.get("skippedCount") or 0),
                "failedCount": int(s.get("failedCount") or 0),
                "currentTitle": s.get("currentTitle", ""),
                "message": s.get("message", ""),
            }
            for s in snapshots
        ]
        return aggregate

    def get_scrape_progress(self, source_id: str | None = None) -> dict[str, Any]:
        """返回采集进度快照；传 source_id 时只返回该源的进度。"""
        if source_id:
            snapshot = self._source_progress.get(source_id)
            if snapshot:
                return dict(snapshot)
        progress = getattr(self, "_scrape_progress", None)
        if not isinstance(progress, dict) or not progress:
            empty = self._new_progress("")
            empty.update(
                status="idle",
                message="当前没有采集任务",
                sourceCount=0,
                finishedCount=0,
                groupCount=0,
                sources=[],
            )
            return empty
        return dict(progress)

    def start_interrupted_scrape_recovery(self) -> None:
        """容器启动后在后台恢复中断采集，不阻塞 API 就绪。"""
        if self._recovery_task is None or self._recovery_task.done():
            self._recovery_task = asyncio.create_task(
                self._recover_interrupted_scrapes_safe(),
                name="avspider-scrape-recovery",
            )

    async def stop_interrupted_scrape_recovery(self) -> None:
        task = self._recovery_task
        self._recovery_task = None
        if task is None or task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def _recover_interrupted_scrapes_safe(self) -> None:
        try:
            result = await self.recover_interrupted_scrapes()
            if result.get("interrupted"):
                logger.info("中断采集恢复结果: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("自动恢复中断采集失败")

    async def recover_interrupted_scrapes(self) -> dict[str, Any]:
        """收尾上次进程遗留的 running 日志，并重新执行仍启用的采集源。

        内存中的协程无法跨容器重启续传，因此采用整源重跑；入库、墓碑和番号
        判重负责消除重复，批量接口继续保证同站点串行、异站点并行。
        """
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, source_id, message, logs_json FROM custom_scrape_logs "
                "WHERE status = 'running' ORDER BY id"
            ).fetchall()
        if not rows:
            return {"interrupted": 0, "restarted": 0, "sourceIds": []}

        enabled_ids = {
            str(item.get("id") or "")
            for item in self.custom.list_sources()
            if item.get("enabled")
        }
        interrupted_at = utc_now_iso()
        candidates: list[str] = []
        seen: set[str] = set()
        with self.db.session() as conn:
            for row in rows:
                source_id = str(row["source_id"])
                try:
                    detail_logs = json.loads(row["logs_json"] or "[]")
                    if not isinstance(detail_logs, list):
                        detail_logs = []
                except (TypeError, ValueError):
                    detail_logs = []
                detail_logs.append("容器重启，原采集中断；仍启用的规则将自动重新采集")
                conn.execute(
                    "UPDATE custom_scrape_logs SET status = 'error', finished_at = ?, "
                    "message = ?, logs_json = ? WHERE id = ? AND status = 'running'",
                    (
                        interrupted_at,
                        "容器重启导致任务中断，已自动发起恢复采集",
                        json.dumps(detail_logs, ensure_ascii=False),
                        int(row["id"]),
                    ),
                )
                self._active_log_ids.pop(source_id, None)
                self._active_log_at.pop(source_id, None)
                if source_id in enabled_ids and source_id not in seen:
                    seen.add(source_id)
                    candidates.append(source_id)

        if not candidates:
            return {"interrupted": len(rows), "restarted": 0, "sourceIds": []}

        logger.warning("检测到 %s 条中断采集日志，自动重跑 %s 个采集源", len(rows), len(candidates))
        result = await self.run_scrape_batch(
            candidates,
            fetch_details=True,
            skip_existing=True,
        )
        return {
            "interrupted": len(rows),
            "restarted": len(candidates),
            "sourceIds": candidates,
            "message": result.get("message") or "",
        }

    def _start_scrape_log(self, source_id: str, started_at: str) -> int | None:
        """采集开始就先落一条 running 日志，避免并行采集时日志页看不到任务。

        返回日志行 ID，采集结束后由 ``_record_scrape_log`` 更新同一行。
        """
        if not source_id.startswith("custom_"):
            return None
        source_name = self._source_display_name(source_id)
        try:
            with self.db.session() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO custom_scrape_logs (
                        source_id, source_name, started_at, finished_at, status,
                        list_item_count, saved_count, skipped_count, tombstone_skipped,
                        no_magnet_skipped, detail_failed_count, message, logs_json
                    ) VALUES (?, ?, ?, '', 'running', 0, 0, 0, 0, 0, 0, '采集中…', '[]')
                    """,
                    (source_id, source_name, started_at),
                )
                conn.execute(
                    """
                    DELETE FROM custom_scrape_logs
                    WHERE source_id = ? AND id NOT IN (
                        SELECT id FROM custom_scrape_logs
                        WHERE source_id = ?
                        ORDER BY id DESC
                        LIMIT 50
                    )
                    """,
                    (source_id, source_id),
                )
                log_id = int(cursor.lastrowid or 0)
        except Exception as exc:  # 日志写入失败不能影响采集
            logger.warning("创建采集日志失败 %s: %s", source_id, exc)
            return None
        if log_id:
            self._active_log_ids[source_id] = log_id
            self._active_log_at[source_id] = 0.0
        return log_id or None

    def _touch_running_log(self, source_id: str) -> None:
        """把运行中进度回写到 running 日志（最多 2.5 秒一次），让日志页实时可见。"""
        log_id = self._active_log_ids.get(source_id)
        if not log_id:
            return
        snapshot = self._source_progress.get(source_id)
        if not snapshot or not snapshot.get("running"):
            return
        now = time.monotonic()
        if now - self._active_log_at.get(source_id, 0.0) < 2.5:
            return
        self._active_log_at[source_id] = now
        message = str(snapshot.get("message") or "采集中…")
        current_title = str(snapshot.get("currentTitle") or "")
        detail_logs = [part for part in (message, current_title) if part]
        try:
            with self.db.session() as conn:
                conn.execute(
                    """
                    UPDATE custom_scrape_logs
                    SET finished_at = '', status = 'running',
                        list_item_count = ?, saved_count = ?, skipped_count = ?,
                        detail_failed_count = ?, message = ?, logs_json = ?
                    WHERE id = ?
                    """,
                    (
                        int(snapshot.get("processed") or 0),
                        int(snapshot.get("savedCount") or 0),
                        int(snapshot.get("skippedCount") or 0),
                        int(snapshot.get("failedCount") or 0),
                        message,
                        json.dumps(detail_logs, ensure_ascii=False),
                        log_id,
                    ),
                )
        except Exception as exc:  # noqa: BLE001 - 进度回写失败不应影响采集
            logger.warning("更新采集进度日志失败 %s: %s", source_id, exc)

    def _record_scrape_log(
        self,
        source_id: str,
        started_at: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
        message: str = "",
        log_id: int | None = None,
    ) -> None:
        """写入/更新一条采集日志，并只保留该源最近 50 条。"""
        if not source_id.startswith("custom_"):
            return
        result = result or {}
        source_name = ""
        source = self.custom.get_source(source_id)
        if source:
            source_name = str(source.get("name") or "")
        row = (
            source_id,
            source_name,
            started_at,
            utc_now_iso(),
            status,
            int(result.get("listItemCount") or 0),
            int(result.get("savedCount") or 0),
            int(result.get("skippedCount") or 0),
            int(result.get("tombstoneSkipped") or 0),
            int(result.get("noMagnetSkipped") or 0),
            int(result.get("detailFailedCount") or 0),
            str(result.get("message") or message),
            json.dumps(result.get("logs") or [], ensure_ascii=False),
        )
        if log_id:
            # 复用采集开始时创建的 running 行，保证日志页不会出现两条重复记录
            row = (*row[1:], log_id)
        try:
            with self.db.session() as conn:
                if log_id:
                    conn.execute(
                        """
                        UPDATE custom_scrape_logs
                        SET source_name = ?, started_at = ?, finished_at = ?, status = ?,
                            list_item_count = ?, saved_count = ?, skipped_count = ?,
                            tombstone_skipped = ?, no_magnet_skipped = ?,
                            detail_failed_count = ?, message = ?, logs_json = ?
                        WHERE id = ?
                        """,
                        row,
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO custom_scrape_logs (
                            source_id, source_name, started_at, finished_at, status,
                            list_item_count, saved_count, skipped_count, tombstone_skipped,
                            no_magnet_skipped, detail_failed_count, message, logs_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        row,
                    )
                    # 每个采集源只保留最近 50 条日志
                    conn.execute(
                        """
                        DELETE FROM custom_scrape_logs
                        WHERE source_id = ? AND id NOT IN (
                            SELECT id FROM custom_scrape_logs
                            WHERE source_id = ?
                            ORDER BY id DESC
                            LIMIT 50
                        )
                        """,
                        (source_id, source_id),
                    )
        except Exception as exc:  # 日志写入失败不能影响采集结果
            logger.warning("写入采集日志失败 %s: %s", source_id, exc)
        finally:
            self._active_log_ids.pop(source_id, None)
            self._active_log_at.pop(source_id, None)

    @staticmethod
    def _log_row_to_dict(r: Any) -> dict[str, Any]:
        """采集日志行转字典；logs_json 解析失败时按空列表处理。"""
        try:
            detail_logs = json.loads(r["logs_json"] or "[]")
        except (TypeError, ValueError):
            detail_logs = []
        return {
            "id": int(r["id"]),
            "sourceId": r["source_id"],
            "sourceName": r["source_name"],
            "startedAt": r["started_at"],
            "finishedAt": r["finished_at"],
            "status": r["status"],
            "listItemCount": int(r["list_item_count"]),
            "savedCount": int(r["saved_count"]),
            "skippedCount": int(r["skipped_count"]),
            "tombstoneSkipped": int(r["tombstone_skipped"]),
            "noMagnetSkipped": int(r["no_magnet_skipped"]),
            "detailFailedCount": int(r["detail_failed_count"]),
            "message": r["message"],
            "logs": detail_logs if isinstance(detail_logs, list) else [],
        }

    def list_scrape_logs(self, source_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """返回某个采集源最近的采集日志（按时间倒序）。"""
        limit = max(1, min(int(limit), 50))
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT * FROM custom_scrape_logs
                WHERE source_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (source_id, limit),
            ).fetchall()
        return [self._log_row_to_dict(r) for r in rows]

    @staticmethod
    def _parse_log_time(value: str) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed

    def scrape_log_overview(
        self, *, since: str = "", until: str = "", limit: int = 1000
    ) -> dict[str, Any]:
        """跨采集源的日志汇总：一次看清每个规则解析/入库/跳过/失败，并标出异常。

        时间范围由调用方按本地时区换算后传入；不传表示全部。范围内没有日志的
        已启用规则也会列出（runCount=0），避免“规则没跑”被漏掉。
        """
        since_at = self._parse_log_time(since)
        until_at = self._parse_log_time(until)
        limit = max(1, min(int(limit), 2000))
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM custom_scrape_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        logs: list[dict[str, Any]] = []
        for row in rows:
            log = self._log_row_to_dict(row)
            started = self._parse_log_time(str(log.get("startedAt") or ""))
            if since_at and (started is None or started < since_at):
                continue
            if until_at and (started is None or started >= until_at):
                continue
            logs.append(log)

        enabled: dict[str, bool] = {}
        names: dict[str, str] = {}
        for item in self.custom.list_sources():
            sid = str(item.get("id") or "")
            if not sid:
                continue
            enabled[sid] = bool(item.get("enabled"))
            names[sid] = str(item.get("name") or sid)

        zero = {
            "runCount": 0,
            "listItemCount": 0,
            "savedCount": 0,
            "skippedCount": 0,
            "tombstoneSkipped": 0,
            "noMagnetSkipped": 0,
            "detailFailedCount": 0,
            "failedRuns": 0,
            "runningRuns": 0,
        }
        buckets: dict[str, dict[str, Any]] = {}
        totals = dict(zero)
        for log in logs:
            sid = str(log.get("sourceId") or "")
            if not sid:
                continue
            bucket = buckets.get(sid)
            if bucket is None:
                bucket = {
                    **zero,
                    "sourceId": sid,
                    "sourceName": str(log.get("sourceName") or ""),
                    "lastStartedAt": "",
                    "lastFinishedAt": "",
                    "lastStatus": "",
                    "lastMessage": "",
                }
                buckets[sid] = bucket
            for key in (
                "listItemCount",
                "savedCount",
                "skippedCount",
                "tombstoneSkipped",
                "noMagnetSkipped",
                "detailFailedCount",
            ):
                bucket[key] += int(log.get(key) or 0)
            bucket["runCount"] += 1
            status_value = str(log.get("status") or "")
            if status_value == "running":
                bucket["runningRuns"] += 1
            elif status_value != "ok":
                bucket["failedRuns"] += 1
            # 行已按 id 倒序，每个源第一次遇到的即最近一次
            if not bucket["lastStartedAt"]:
                bucket["lastStartedAt"] = str(log.get("startedAt") or "")
                bucket["lastFinishedAt"] = str(log.get("finishedAt") or "")
                bucket["lastStatus"] = status_value
                bucket["lastMessage"] = str(log.get("message") or "")

        for key in totals:
            totals[key] = sum(int(bucket[key]) for bucket in buckets.values())

        items: list[dict[str, Any]] = []
        for sid, bucket in buckets.items():
            problems: list[str] = []
            if bucket["runningRuns"]:
                problems.append(f"{bucket['runningRuns']} 次采集中")
            if bucket["failedRuns"]:
                problems.append(f"{bucket['failedRuns']} 次采集失败")
            if bucket["detailFailedCount"]:
                problems.append(f"{bucket['detailFailedCount']} 条详情/封面失败")
            items.append(
                {
                    **bucket,
                    "sourceName": bucket["sourceName"] or names.get(sid) or sid,
                    "enabled": enabled.get(sid, True),
                    "hasProblem": bool(bucket["failedRuns"] or bucket["detailFailedCount"]),
                    "problemReason": "，".join(problems),
                }
            )
        # 已启用但范围内完全没有日志：提示未采集，避免规则静默失效被忽略
        for sid, name in names.items():
            if sid in buckets or not enabled.get(sid):
                continue
            items.append(
                {
                    **zero,
                    "sourceId": sid,
                    "sourceName": name,
                    "lastStartedAt": "",
                    "lastFinishedAt": "",
                    "lastStatus": "",
                    "lastMessage": "",
                    "enabled": True,
                    "hasProblem": True,
                    "problemReason": "该时间范围内没有采集记录",
                }
            )

        def sort_key(item: dict[str, Any]) -> tuple[int, int, str]:
            if item["hasProblem"]:
                rank = 0
            elif item["runCount"]:
                rank = 1
            else:
                rank = 2
            return (rank, -int(item["runCount"]), str(item["lastStartedAt"]))

        items.sort(key=sort_key)

        # 最近几次采集（跨规则、按开始时间正序）：供客户端画折线图观察波动与异常
        recent_logs = sorted(
            logs[:12],
            key=lambda item: self._parse_log_time(str(item.get("startedAt") or ""))
            or datetime.min.replace(tzinfo=timezone.utc),
        )
        recent_runs = [
            {
                "startedAt": str(log.get("startedAt") or ""),
                "sourceName": str(log.get("sourceName") or ""),
                "status": str(log.get("status") or ""),
                "savedCount": int(log.get("savedCount") or 0),
                "skippedCount": int(log.get("skippedCount") or 0)
                + int(log.get("tombstoneSkipped") or 0)
                + int(log.get("noMagnetSkipped") or 0),
                "failedCount": int(log.get("detailFailedCount") or 0),
            }
            for log in recent_logs
        ]

        return {
            "since": since,
            "until": until,
            "totals": totals,
            "sources": items,
            "recentRuns": recent_runs,
        }

    # ------------------------------------------------------------------
    # 采集失败条目队列：详情补抓 / 入库失败的条目单独留痕，可只重试这些条目
    # ------------------------------------------------------------------

    def _record_scrape_failure(
        self, source_id: str, item: dict[str, Any], error: str
    ) -> None:
        """把一条失败的采集条目写入失败队列（同一源同一外链只保留一条）。"""
        if not source_id.startswith("custom_"):
            return
        ext_id = str(item.get("externalId") or "").strip()
        if not ext_id:
            return
        now = utc_now_iso()
        title = str(item.get("title") or item.get("code") or ext_id)
        code = str(item.get("code") or "").strip()
        detail_url = str(item.get("detailUrl") or "")
        try:
            with self.db.session() as conn:
                conn.execute(
                    """
                    INSERT INTO scrape_failures (
                        source_id, external_id, title, code, detail_url, error,
                        attempts, first_failed_at, last_attempt_at, resolved
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 0)
                    ON CONFLICT(source_id, external_id) DO UPDATE SET
                        title = excluded.title,
                        code = CASE WHEN excluded.code != '' THEN excluded.code
                                    ELSE scrape_failures.code END,
                        detail_url = excluded.detail_url,
                        error = excluded.error,
                        attempts = scrape_failures.attempts + 1,
                        last_attempt_at = excluded.last_attempt_at,
                        resolved = 0
                    """,
                    (source_id, ext_id, title, code, detail_url, error, now, now),
                )
        except Exception as exc:  # 记录失败不能影响采集主流程
            logger.warning("写入失败条目失败 %s/%s: %s", source_id, ext_id, exc)

    def _resolve_scrape_failure(self, source_id: str, external_id: str) -> None:
        """条目入库成功后，把它从失败队列里标记为已解决。"""
        if not source_id.startswith("custom_") or not external_id:
            return
        try:
            with self.db.session() as conn:
                conn.execute(
                    """
                    UPDATE scrape_failures SET resolved = 1, error = ''
                    WHERE source_id = ? AND external_id = ? AND resolved = 0
                    """,
                    (source_id, external_id),
                )
        except Exception as exc:
            logger.warning("更新失败队列状态失败 %s/%s: %s", source_id, external_id, exc)

    def count_scrape_failures(self, source_id: str) -> int:
        """未解决的失败条目数量（给采集源列表做角标）。"""
        if not source_id.startswith("custom_"):
            return 0
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT COUNT(1) AS c FROM scrape_failures WHERE source_id = ? AND resolved = 0",
                (source_id,),
            ).fetchone()
        return int(row["c"] if row else 0)

    def list_scrape_failures(
        self, source_id: str, *, include_resolved: bool = False, limit: int = 200
    ) -> list[dict[str, Any]]:
        """返回某采集源的失败条目（默认只看未解决的）。"""
        if not source_id.startswith("custom_"):
            return []
        limit = max(1, min(int(limit), 500))
        where = "source_id = ?" + ("" if include_resolved else " AND resolved = 0")
        with self.db.session() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM scrape_failures
                WHERE {where}
                ORDER BY resolved ASC, last_attempt_at DESC
                LIMIT ?
                """,
                (source_id, limit),
            ).fetchall()
        return [
            {
                "sourceId": r["source_id"],
                "externalId": r["external_id"],
                "title": r["title"],
                "code": r["code"] or "",
                "detailUrl": r["detail_url"],
                "error": r["error"],
                "attempts": int(r["attempts"]),
                "firstFailedAt": r["first_failed_at"],
                "lastAttemptAt": r["last_attempt_at"],
                "resolved": bool(r["resolved"]),
            }
            for r in rows
        ]

    def abandon_scrape_failure(self, source_id: str, external_id: str) -> bool:
        """放弃单条失败条目：移出失败队列并写入墓碑，后续采集与重试都不再处理。"""
        if not source_id.startswith("custom_") or not external_id:
            return False
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT title, code FROM scrape_failures WHERE source_id = ? AND external_id = ?",
                (source_id, external_id),
            ).fetchone()
            if not row:
                return False
            conn.execute(
                "DELETE FROM scrape_failures WHERE source_id = ? AND external_id = ?",
                (source_id, external_id),
            )
            conn.execute(
                """
                INSERT INTO deleted_movies (source_id, external_id, title, code, deleted_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source_id, external_id) DO UPDATE SET
                    title = excluded.title,
                    code = CASE WHEN excluded.code != '' THEN excluded.code
                                ELSE deleted_movies.code END,
                    deleted_at = excluded.deleted_at
                """,
                (source_id, external_id, row["title"] or "", row["code"] or "", utc_now_iso()),
            )
        return True

    def abandon_all_scrape_failures(self, source_id: str, *, tombstone: bool = True) -> int:
        """全部放弃未解决的失败条目，默认同时写墓碑，避免下次采集又被塞回队列。"""
        if not source_id.startswith("custom_"):
            return 0
        with self.db.session() as conn:
            rows = conn.execute(
                """
                SELECT external_id, title, code FROM scrape_failures
                WHERE source_id = ? AND resolved = 0
                """,
                (source_id,),
            ).fetchall()
            if not rows:
                return 0
            conn.execute(
                "DELETE FROM scrape_failures WHERE source_id = ? AND resolved = 0",
                (source_id,),
            )
            if tombstone:
                now = utc_now_iso()
                conn.executemany(
                    """
                    INSERT INTO deleted_movies (source_id, external_id, title, code, deleted_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(source_id, external_id) DO UPDATE SET
                        title = excluded.title,
                        code = CASE WHEN excluded.code != '' THEN excluded.code
                                    ELSE deleted_movies.code END,
                        deleted_at = excluded.deleted_at
                    """,
                    [
                        (source_id, r["external_id"], r["title"] or "", r["code"] or "", now)
                        for r in rows
                    ],
                )
        return len(rows)

    async def retry_scrape_failures(self, source_id: str, *, limit: int = 100) -> dict[str, Any]:
        """只重试失败队列里的条目；与同站点的采集任务严格串行。"""
        if not source_id.startswith("custom_"):
            raise ValueError("仅自定义采集源支持失败重试")
        async with self._site_lock(source_id):
            return await self._retry_scrape_failures_locked(source_id, limit=limit)

    async def _retry_scrape_failures_locked(
        self, source_id: str, *, limit: int = 100
    ) -> dict[str, Any]:
        """重新补抓详情 → 尝试入库 → 成功则移出队列。"""
        if source_id in self._running_sources:
            raise RuntimeError("该采集源正在采集，请稍后再试")
        if self._batch_running:
            raise RuntimeError("批量采集正在执行，请稍后再试")

        failures = self.list_scrape_failures(source_id, limit=limit)
        if not failures:
            return {
                "sourceId": source_id,
                "attempted": 0,
                "savedCount": 0,
                "failedCount": 0,
                "resolvedCount": 0,
                "message": "失败队列为空，无需重试",
                "logs": [],
            }

        if not self._running_sources and not self._batch_running:
            self._source_progress.clear()
            self._parallel_meta = {}
        self._running_sources.add(source_id)
        started_at = utc_now_iso()
        log_id = self._start_scrape_log(source_id, started_at)
        self._source_progress[source_id] = {
            **self._new_progress(source_id, self._source_display_name(source_id)),
            "running": True,
            "status": "running",
            "page": 1,
            "totalPages": 1,
            "totalItems": len(failures),
            "message": f"准备重试 {len(failures)} 条失败条目",
            "startedAt": started_at,
        }
        self._sync_aggregate()
        logs: list[str] = []
        saved = 0
        failed = 0
        resolved = 0

        def add_log(line: str) -> None:
            if len(logs) < 200:
                logs.append(line)

        try:
            try:
                self.custom.ensure_definition(source_id)
            except ValueError as exc:
                raise PluginError(str(exc)) from exc
            context: dict[str, Any] = {}
            total = len(failures)
            for idx, row in enumerate(failures, 1):
                ext_id = str(row.get("externalId") or "")
                label = str(row.get("title") or ext_id or "未知影片")
                tag = f"[{idx}/{total}]"
                self._update_progress(
                    source_id,
                    processed=idx,
                    currentTitle=label,
                    message=f"{tag} 重试 {label}",
                )
                add_log(f"{tag} {label}：开始重试")
                if ext_id and self._is_tombstoned(
                    source_id, ext_id, str(row.get("code") or "")
                ):
                    self._resolve_scrape_failure(source_id, ext_id)
                    resolved += 1
                    add_log(f"{tag} {label}：已删除过（墓碑），移出失败队列")
                    continue
                item: dict[str, Any] = {
                    "externalId": ext_id,
                    "title": label,
                    "code": str(row.get("code") or ""),
                    "detailUrl": str(row.get("detailUrl") or ""),
                }
                try:
                    detail_res = await self._execute_source(
                        source_id,
                        {
                            "action": "detail",
                            "category": "latest",
                            "keyword": "",
                            "page": 1,
                            "externalId": ext_id,
                            "detailUrl": str(row.get("detailUrl") or ""),
                            "listItem": item,
                            "context": context,
                        },
                        context,
                    )
                    detail_items = detail_res.get("items") or []
                    if detail_items:
                        merged = dict(item)
                        for key, value in detail_items[0].items():
                            if isinstance(value, str) and not value.strip():
                                continue
                            if isinstance(value, (list, dict)) and not value:
                                continue
                            merged[key] = value
                        item = merged
                    if not str(item.get("coverUrl") or "").strip():
                        failed += 1
                        msg = "仍未采集到电影封面，未入库"
                        add_log(f"{tag} {label}：{msg}")
                        self._record_scrape_failure(source_id, item, msg)
                        continue
                    valid_magnets = [
                        m
                        for m in (item.get("magnets") or [])
                        if str(m.get("uri") or "").strip().startswith("magnet:")
                    ]
                    if not valid_magnets:
                        failed += 1
                        msg = "仍未解析到磁力链接"
                        add_log(f"{tag} {label}：{msg}")
                        self._record_scrape_failure(source_id, item, msg)
                        continue
                    movie_id = await self.save_scraped_item(source_id, item)
                    if movie_id == 0:
                        resolved += 1
                        self._resolve_scrape_failure(source_id, ext_id)
                        add_log(f"{tag} {label}：已入库（同番号），移出失败队列")
                        continue
                    saved += 1
                    resolved += 1
                    self._resolve_scrape_failure(source_id, ext_id)
                    add_log(f"{tag} {label}：重试成功，已入库")
                except Exception as exc:
                    failed += 1
                    add_log(f"{tag} {label}：重试失败 - {exc}")
                    self._record_scrape_failure(source_id, item, f"重试失败：{exc}")
                finally:
                    self._update_progress(source_id, savedCount=saved, failedCount=failed)
        except Exception as exc:
            # 重试整体失败也要收尾，避免日志里留下永远 running 的记录
            self._record_scrape_log(
                source_id,
                started_at,
                status="error",
                message=f"失败重试中断：{exc}",
                log_id=log_id,
            )
            self._update_progress(
                source_id,
                running=False,
                status="error",
                finishedAt=utc_now_iso(),
                message=f"失败重试中断：{exc}",
            )
            raise
        finally:
            self._running_sources.discard(source_id)

        message = f"失败重试结束：成功 {saved} 条"
        if failed:
            message += f"，仍失败 {failed} 条"
        if resolved:
            message += f"，移出队列 {resolved} 条"
        self._update_progress(
            source_id,
            running=False,
            status="ok",
            finishedAt=utc_now_iso(),
            message=message,
        )
        result = {
            "sourceId": source_id,
            "attempted": len(failures),
            "savedCount": saved,
            "failedCount": failed,
            "resolvedCount": resolved,
            "message": message,
            "logs": logs,
        }
        # 同样写入采集日志，方便在前端日志列表里看到补偿记录
        self._record_scrape_log(
            source_id,
            started_at,
            status="ok" if failed == 0 else "error",
            result={
                "listItemCount": len(failures),
                "savedCount": saved,
                "detailFailedCount": failed,
                "message": f"[失败重试] {message}",
                "logs": logs,
            },
            log_id=log_id,
        )
        return result

    async def _execute_source(
        self,
        source_id: str,
        payload: dict[str, Any],
        context: dict[str, Any],
    ) -> dict[str, Any]:
        """Route to a built-in plugin or a user-defined custom source."""
        if source_id.startswith("custom_"):
            return await self.custom.execute(source_id, payload)
        return await self.plugins.execute_scraper(source_id, payload)

    async def _run_scrape_impl(
        self,
        *,
        source_id: str,
        action: str = "list",
        category: str = "latest",
        keyword: str = "",
        page: int = 1,
        pages: int | None = None,
        external_id: str = "",
        fetch_details: bool = True,
        skip_existing: bool | None = None,
    ) -> dict[str, Any]:
        """Run a scraper plugin across 1..N pages, skipping existing movies when configured."""
        is_custom = source_id.startswith("custom_")
        if is_custom:
            try:
                definition = self.custom.ensure_definition(source_id)
            except ValueError as exc:
                raise PluginError(str(exc)) from exc
            raw_cfg: dict[str, Any] = {}
            context: dict[str, Any] = {}
            default_pages = max(
                1, min(definition.behavior.maxPagesPerRun, definition.list.maxPages or 1)
            )
        else:
            manifest, _, raw_cfg = self.plugins.get_plugin("scraper", source_id)
            context = self.network.build_scrape_context(
                source_id=source_id,
                requires_proxy=bool(manifest.get("requiresProxy", True)),
                requires_cf_bypass=bool(manifest.get("requiresCfBypass", False)),
            )
            default_pages = int(raw_cfg.get("pagesPerRun") or 1)

        if action == "detail":
            total_pages = 1
        else:
            selected_pages = pages if pages is not None else default_pages
            total_pages = max(1, min(int(selected_pages), 20))
        self._update_progress(source_id, totalPages=total_pages, message=f"准备采集 {total_pages} 页")

        effective_skip = (
            bool(raw_cfg.get("skipExisting", True))
            if skip_existing is None
            else bool(skip_existing)
        )

        saved_ids: list[int] = []
        skipped_count = 0
        tombstone_skipped = 0
        no_magnet_skipped = 0
        detail_failures = 0
        detail_ok = 0
        detail_retried = 0
        list_item_count = 0
        processed_items = 0
        errors: list[str] = []
        logs: list[str] = []
        # 详情页对并发非常敏感，串行 + 轻微间隔可避免 429/重定向风暴
        sem = asyncio.Semaphore(1)
        last_page = page
        last_has_more = False

        def add_log(line: str) -> None:
            if len(logs) < 200:
                logs.append(line)

        async def _process_item(
            item: dict[str, Any], page_no: int, index: int, page_total: int
        ) -> None:
            nonlocal skipped_count, tombstone_skipped, detail_retried
            nonlocal detail_failures, no_magnet_skipped, detail_ok, processed_items
            async with sem:
                label = str(item.get("title") or item.get("code") or item.get("externalId") or "未知影片")
                # 每条日志带页码与条内进度，便于判断采集跑到哪一页、卡在哪一条
                tag = f"第 {page_no}/{total_pages} 页 [{index}/{page_total}]"
                processed_items += 1
                self._update_progress(
                    source_id,
                    page=page_no,
                    totalItems=page_total,
                    processed=processed_items,
                    currentTitle=label,
                    message=f"第 {page_no}/{total_pages} 页 [{index}/{page_total}] 处理中",
                )
                try:
                    ext_id = str(item.get("externalId") or "").strip()
                    # 墓碑优先：被手动删除过的条目直接跳过，不再补抓详情
                    if effective_skip and action == "list" and ext_id and self._is_tombstoned(
                        source_id, ext_id, str(item.get("code") or "")
                    ):
                        tombstone_skipped += 1
                        add_log(f"{tag} {label}：已删除过（墓碑），跳过")
                        return
                    if (
                        effective_skip
                        and action == "list"
                        and ext_id
                        and self._is_existing_complete(source_id, ext_id, str(item.get("code") or ""))
                    ):
                        skipped_count += 1
                        add_log(f"{tag} {label}：已入库（同番号或外部 ID），跳过")
                        return

                    if (
                        fetch_details
                        and action == "list"
                        and ext_id
                        and (not item.get("magnets") or not item.get("actors"))
                    ):
                        last_exc: Exception | None = None
                        for attempt in range(DETAIL_RETRY_TIMES + 1):
                            try:
                                # 重试间隔递增，避免把站点打出 429
                                await asyncio.sleep(0.3 * (attempt + 1))
                                detail_res = await self._execute_source(
                                    source_id,
                                    {
                                        "action": "detail",
                                        "category": category,
                                        "keyword": keyword,
                                        "page": 1,
                                        "externalId": ext_id,
                                        "detailUrl": str(item.get("detailUrl") or ""),
                                        "listItem": item,
                                        "context": context,
                                    },
                                    context,
                                )
                                detail_items = detail_res.get("items") or []
                                if detail_items:
                                    # 详情字段为空时不覆盖列表页已有值（尤其是封面）
                                    merged = dict(item)
                                    for key, value in detail_items[0].items():
                                        if isinstance(value, str) and not value.strip():
                                            continue
                                        if isinstance(value, (list, dict)) and not value:
                                            continue
                                        merged[key] = value
                                    item = merged
                                    detail_ok += 1
                                last_exc = None
                                if attempt:
                                    detail_retried += 1
                                    add_log(f"{tag} {label}：详情第 {attempt} 次重试成功")
                                break
                            except Exception as detail_exc:
                                last_exc = detail_exc
                                if attempt < DETAIL_RETRY_TIMES:
                                    add_log(
                                        f"{tag} {label}：详情抓取失败（{detail_exc}），"
                                        f"准备第 {attempt + 1} 次重试"
                                    )
                        if last_exc is not None:
                            detail_failures += 1
                            logger.warning("详情补抓失败 %s/%s: %s", source_id, ext_id, last_exc)
                            add_log(
                                f"{tag} {label}：详情重试 {DETAIL_RETRY_TIMES} 次仍失败 - {last_exc}"
                            )
                            # 记进失败队列，之后可以只重试失败条目，不用整源重跑
                            self._record_scrape_failure(source_id, item, f"详情抓取失败：{last_exc}")
                            return

                    # 详情页解析出的番号通常比列表页更准确：入库前再按番号查一次重/墓碑
                    detail_code = str(item.get("code") or "")
                    if (
                        action == "list"
                        and ext_id
                        and detail_code
                        and self._is_tombstoned(source_id, ext_id, detail_code)
                    ):
                        tombstone_skipped += 1
                        add_log(f"{tag} {label}：已删除过（墓碑，番号 {detail_code}），跳过")
                        return
                    if (
                        effective_skip
                        and action == "list"
                        and ext_id
                        and detail_code
                        and self._is_existing_complete(source_id, ext_id, detail_code)
                    ):
                        skipped_count += 1
                        add_log(f"{tag} {label}：已入库（同番号 {detail_code}），跳过")
                        return

                    # 没有封面地址的影片不入库；记入失败队列，修正封面规则后可单独重试。
                    if action == "list" and not str(item.get("coverUrl") or "").strip():
                        detail_failures += 1
                        msg = "未采集到电影封面，未入库（检查列表与详情的封面规则）"
                        add_log(f"{tag} {label}：{msg}")
                        self._record_scrape_failure(source_id, item, msg)
                        return

                    # 仅在采集入库场景强制“有磁力才入库”，避免本地库出现无法下载的空条目
                    if action == "list":
                        valid_magnets = [
                            m
                            for m in (item.get("magnets") or [])
                            if str(m.get("uri") or "").strip().startswith("magnet:")
                        ]
                        if not valid_magnets:
                            no_magnet_skipped += 1
                            add_log(f"{tag} {label}：未解析到磁力链接，未入库（检查磁力规则或接口参数）")
                            return

                    movie_id = await self.save_scraped_item(source_id, item)
                    if movie_id == 0:
                        # 并行采集时另一来源刚写入了同番号影片
                        skipped_count += 1
                        self._resolve_scrape_failure(source_id, ext_id)
                        add_log(f"{tag} {label}：已入库（同番号），跳过")
                        return
                    saved_ids.append(movie_id)
                    self._resolve_scrape_failure(source_id, ext_id)
                    add_log(f"{tag} {label}：已入库")
                except Exception as exc:
                    errors.append(str(exc))
                    add_log(f"{tag} {label}：入库失败 - {exc}")
                    self._record_scrape_failure(source_id, item, f"入库失败：{exc}")
                finally:
                    self._update_progress(
                        source_id,
                        savedCount=len(saved_ids),
                        skippedCount=skipped_count,
                        failedCount=detail_failures,
                    )

        for cur_page in range(page, page + total_pages):
            last_page = cur_page
            add_log(f"第 {cur_page}/{total_pages} 页：开始抓取")
            self._update_progress(
                source_id,
                page=cur_page,
                totalPages=total_pages,
                totalItems=0,
                currentTitle="",
                message=f"第 {cur_page}/{total_pages} 页：抓取列表页中",
            )
            payload = {
                "action": action,
                "category": category,
                "keyword": keyword,
                "page": cur_page,
                "externalId": external_id,
                "context": context,
            }
            res: dict[str, Any] | None = None
            for attempt in range(PAGE_RETRY_TIMES + 1):
                try:
                    res = await self._execute_source(source_id, payload, context)
                    break
                except Exception as exc:  # noqa: BLE001 - 单页失败先重试，仍失败才结束
                    if attempt < PAGE_RETRY_TIMES:
                        add_log(
                            f"第 {cur_page}/{total_pages} 页抓取失败（{exc}），"
                            f"{int(PAGE_RETRY_DELAY)} 秒后重试"
                        )
                        await asyncio.sleep(PAGE_RETRY_DELAY)
                        continue
                    errors.append(str(exc))
                    add_log(f"第 {cur_page}/{total_pages} 页重试后仍失败 - {exc}")
            if res is None:
                break
            items = list(res.get("items") or [])
            list_item_count += len(items)
            last_has_more = bool(res.get("hasMore", False))
            self._update_progress(
                source_id,
                totalItems=len(items),
                message=f"第 {cur_page}/{total_pages} 页解析到 {len(items)} 条",
            )
            if items:
                add_log(f"第 {cur_page}/{total_pages} 页解析到 {len(items)} 条，开始逐条处理")
                await asyncio.gather(
                    *(
                        _process_item(it, cur_page, idx, len(items))
                        for idx, it in enumerate(items, 1)
                    )
                )
            else:
                add_log(f"第 {cur_page}/{total_pages} 页未解析到条目（检查列表地址与条目选择器）")
            if not last_has_more:
                break

        summary = [
            f"共解析 {list_item_count} 条",
            f"入库 {len(saved_ids)} 条",
        ]
        if skipped_count:
            summary.append(f"已存在跳过 {skipped_count} 条")
        if tombstone_skipped:
            summary.append(f"墓碑跳过 {tombstone_skipped} 条")
        if no_magnet_skipped:
            summary.append(f"无磁力未入库 {no_magnet_skipped} 条")
        if detail_failures:
            summary.append(f"详情抓取失败 {detail_failures} 条")
        if detail_retried:
            summary.append(f"详情重试后成功 {detail_retried} 条")
        if errors:
            summary.append(f"异常 {len(errors)} 次")
        if list_item_count == 0:
            summary.insert(0, "列表页没有解析到任何条目，请检查列表地址、分页模板和条目选择器")
        message = "，".join(summary)

        return {
            "sourceId": source_id,
            "page": last_page,
            "pagesProcessed": last_page - page + 1,
            "hasMore": last_has_more,
            "listItemCount": list_item_count,
            "detailOkCount": detail_ok,
            "savedCount": len(saved_ids),
            "skippedCount": skipped_count,
            "tombstoneSkipped": tombstone_skipped,
            "noMagnetSkipped": no_magnet_skipped,
            "detailFailedCount": detail_failures,
            "detailRetriedCount": detail_retried,
            "savedMovieIds": saved_ids,
            "message": message,
            "logs": logs,
            "errors": errors,
        }

    async def ingest_external_movie(self, req: IngestMovieRequest) -> int:
        """Persist a movie pushed from the browser extension / userscript."""
        item = {
            "externalId": req.externalId,
            "title": req.title,
            "code": req.code,
            "releaseDate": req.releaseDate,
            "duration": req.duration,
            "studio": req.studio,
            "rating": req.rating,
            "ratingScore": req.ratingScore,
            "actors": req.actors,
            "detailUrl": req.detailUrl,
            "detailHtml": req.detailHtml,
            "coverUrl": req.coverUrl,
            "coverReferer": req.coverReferer,
            "tags": req.tags,
            "magnets": [m.model_dump() for m in req.magnets],
        }
        return await self.save_scraped_item(req.sourceId, item, allow_code_duplicate=True)

    def list_sources(self) -> list[dict[str, str]]:
        """Return enabled scraper/custom sources plus other historical DB sources.

        Disabled plugins and disabled custom sources are intentionally hidden so
        clients never offer a source that cannot be scraped.
        """
        seen: dict[str, str] = {}
        scraper_plugins = self.plugins.list_plugins("scraper")
        for p in scraper_plugins:
            if p.get("enabled"):
                seen[p["id"]] = str(p["manifest"].get("name") or p["id"])
        custom_rows = self.custom.list_sources()
        for item in custom_rows:
            if item.get("enabled"):
                seen[item["id"]] = str(item["name"])
        known_ids = {p["id"] for p in scraper_plugins} | {item["id"] for item in custom_rows}
        with self.db.session() as conn:
            rows = conn.execute("SELECT DISTINCT source_id FROM movies ORDER BY source_id").fetchall()
            for r in rows:
                sid = r["source_id"]
                if sid in known_ids:
                    continue
                seen.setdefault(sid, sid)
        return [{"id": k, "name": v} for k, v in seen.items()]

    def list_tombstones(
        self,
        *,
        source_id: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        size: int = 50,
    ) -> dict[str, Any]:
        """墓碑列表：已手动删除、采集时会被跳过的条目。"""
        page = max(1, page)
        size = max(1, min(size, 200))
        where_clauses: list[str] = []
        params: list[Any] = []
        if source_id:
            where_clauses.append("source_id = ?")
            params.append(source_id.strip())
        if keyword and keyword.strip():
            kw = f"%{keyword.strip()}%"
            where_clauses.append("(title LIKE ? OR external_id LIKE ? OR code LIKE ?)")
            params.extend([kw, kw, kw])
        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        offset = (page - 1) * size
        with self.db.session() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM deleted_movies {where_sql}", params
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0
            rows = conn.execute(
                f"""
                SELECT source_id, external_id, title, code, deleted_at
                FROM deleted_movies
                {where_sql}
                ORDER BY deleted_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, size, offset],
            ).fetchall()
        names = self._source_name_map()
        return {
            "items": [
                {
                    "sourceId": r["source_id"],
                    "sourceName": names.get(str(r["source_id"]), str(r["source_id"])),
                    "externalId": r["external_id"],
                    "title": r["title"] or "",
                    "code": r["code"] or "",
                    "deletedAt": r["deleted_at"],
                }
                for r in rows
            ],
            "total": total,
        }

    def delete_tombstone(self, source_id: str, external_id: str) -> bool:
        """移出单条墓碑：之后采集可以重新入库该条目。"""
        with self.db.session() as conn:
            cursor = conn.execute(
                "DELETE FROM deleted_movies WHERE source_id = ? AND external_id = ?",
                (source_id, external_id),
            )
        return cursor.rowcount > 0

    def clear_tombstones(self, source_id: str | None = None) -> int:
        """清空墓碑（可按源）：清空后这些条目可被重新采集。"""
        with self.db.session() as conn:
            if source_id:
                cursor = conn.execute(
                    "DELETE FROM deleted_movies WHERE source_id = ?", (source_id,)
                )
            else:
                cursor = conn.execute("DELETE FROM deleted_movies")
        count = cursor.rowcount
        self._source_name_cache_at = 0.0
        return max(0, int(count or 0))

    def _collect_code_rules(self, source_id: str | None) -> list[Any]:
        """收集番号归一化规则：指定源就只用该源，否则合并所有自定义源（去重）。"""
        rules: list[Any] = []
        seen: set[tuple[str, str, bool]] = set()

        def push(items: list[Any]) -> None:
            for rule in items:
                key = (rule.pattern, rule.replacement, bool(rule.regex))
                if not rule.pattern or key in seen:
                    continue
                seen.add(key)
                rules.append(rule)

        if source_id:
            push(self.custom.ensure_definition(source_id).codeNormalize)
            return rules
        for item in self.custom.list_sources():
            try:
                push(self.custom.ensure_definition(str(item.get("id") or "")).codeNormalize)
            except ValueError:
                continue
        return rules

    def normalize_existing_codes(
        self, *, source_id: str | None = None, dry_run: bool = False
    ) -> dict[str, Any]:
        """按采集规则里的「番号归一化」批量重写存量番号（影片、墓碑、失败队列）。

        只改写确实变化的行；不合并撞号的记录（可用「相似影片」分组批量清理）。
        """
        rules = self._collect_code_rules(source_id)
        if not rules:
            return {
                "scanned": 0,
                "updated": 0,
                "dryRun": dry_run,
                "samples": [],
                "message": "当前规则里没有配置「番号归一化」，无需重写",
            }

        scanned = 0
        updated = 0
        samples: list[dict[str, str]] = []
        with self.db.session() as conn:
            for table in ("movies", "deleted_movies", "scrape_failures"):
                sql = f"SELECT source_id, external_id, code FROM {table} WHERE code != ''"
                params: list[Any] = []
                if source_id:
                    sql += " AND source_id = ?"
                    params.append(source_id)
                rows = conn.execute(sql, params).fetchall()
                for row in rows:
                    scanned += 1
                    old_code = str(row["code"] or "")
                    new_code = self.custom.normalize_code_with_rules(old_code, rules)
                    if not new_code or new_code == old_code:
                        continue
                    updated += 1
                    if len(samples) < 10:
                        samples.append({"from": old_code, "to": new_code})
                    if not dry_run:
                        conn.execute(
                            f"UPDATE {table} SET code = ? WHERE source_id = ? AND external_id = ?",
                            (new_code, row["source_id"], row["external_id"]),
                        )
        action = "可改写" if dry_run else "已改写"
        return {
            "scanned": scanned,
            "updated": updated,
            "dryRun": dry_run,
            "samples": samples,
            "message": f"扫描 {scanned} 条番号，{action} {updated} 条",
        }

    async def delete_movie(self, movie_id: int) -> bool:
        """Delete one movie and its local cover/detail/gallery files (physical delete)."""
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT source_id, external_id, title, code, cover_local_path, detail_local_path "
                "FROM movies WHERE id = ?",
                (movie_id,),
            ).fetchone()
            if not row:
                return False
            image_rows = conn.execute(
                "SELECT local_path FROM movie_images WHERE movie_id = ?", (movie_id,)
            ).fetchall()
            conn.execute("DELETE FROM movies WHERE id = ?", (movie_id,))
            # 留墓碑：记录 source+externalId 与番号，后续采集按任一命中即跳过
            conn.execute(
                """
                INSERT INTO deleted_movies (source_id, external_id, title, code, deleted_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source_id, external_id) DO UPDATE SET
                    title = excluded.title,
                    code = CASE WHEN excluded.code != '' THEN excluded.code
                                ELSE deleted_movies.code END,
                    deleted_at = excluded.deleted_at
                """,
                (
                    row["source_id"],
                    row["external_id"],
                    row["title"] or "",
                    row["code"] or "",
                    utc_now_iso(),
                ),
            )
        for rel_path in [
            row["cover_local_path"],
            row["detail_local_path"],
            *[r["local_path"] for r in image_rows],
        ]:
            self.storage.delete_file(rel_path)
        return True

    async def delete_movies_by_source(
        self,
        source_id: str,
        *,
        keep_tombstones: bool = False,
        created_from: str = "",
        created_to: str = "",
    ) -> int:
        """按采集源删除影片及本地文件，可用入库时间范围限定。

        keep_tombstones=True 时保留墓碑（防止再次采集回来）；
        默认 False 表示“清空数据”式彻底清理。按时间段清理时只移除本次影片
        对应的墓碑，不影响其它时间段；不传时间仍清空整个源。
        """
        where = "source_id = ?"
        movie_where = "m.source_id = ?"
        params: list[Any] = [source_id]
        if created_from:
            where += " AND created_at >= ?"
            movie_where += " AND m.created_at >= ?"
            params.append(created_from)
        if created_to:
            where += " AND created_at < ?"
            movie_where += " AND m.created_at < ?"
            params.append(created_to)
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT id, external_id, title, code, cover_local_path, detail_local_path "
                f"FROM movies WHERE {where}",
                params,
            ).fetchall()
            if not rows:
                return 0
            image_rows = conn.execute(
                "SELECT mi.local_path FROM movie_images mi "
                f"JOIN movies m ON m.id = mi.movie_id WHERE {movie_where}",
                params,
            ).fetchall()
            conn.execute(f"DELETE FROM movies WHERE {where}", params)
            if keep_tombstones:
                now = utc_now_iso()
                conn.executemany(
                    """
                    INSERT INTO deleted_movies (source_id, external_id, title, code, deleted_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(source_id, external_id) DO UPDATE SET
                        title = excluded.title,
                        code = CASE WHEN excluded.code != '' THEN excluded.code
                                    ELSE deleted_movies.code END,
                        deleted_at = excluded.deleted_at
                    """,
                    [
                        (source_id, r["external_id"], r["title"] or "", r["code"] or "", now)
                        for r in rows
                    ],
                )
            elif created_from or created_to:
                conn.executemany(
                    "DELETE FROM deleted_movies WHERE source_id = ? AND external_id = ?",
                    [(source_id, row["external_id"]) for row in rows],
                )
            else:
                conn.execute("DELETE FROM deleted_movies WHERE source_id = ?", (source_id,))
        for rel_path in [
            *[r["cover_local_path"] for r in rows],
            *[r["detail_local_path"] for r in rows],
            *[r["local_path"] for r in image_rows],
        ]:
            self.storage.delete_file(rel_path)
        return len(rows)

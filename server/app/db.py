"""SQLite database initialization, schema migration, and connection helpers."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'admin',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plugin_configs (
    kind TEXT NOT NULL,
    plugin_id TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, plugin_id)
);

CREATE TABLE IF NOT EXISTS site_cookies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL UNIQUE,
    cookie TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS movies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    release_date TEXT NOT NULL DEFAULT '',
    duration TEXT NOT NULL DEFAULT '',
    studio TEXT NOT NULL DEFAULT '',
    rating TEXT NOT NULL DEFAULT '',
    rating_score REAL NOT NULL DEFAULT 0.0,
    actors TEXT NOT NULL DEFAULT '[]',
    detail_url TEXT NOT NULL DEFAULT '',
    detail_local_path TEXT NOT NULL DEFAULT '',
    cover_url TEXT NOT NULL DEFAULT '',
    cover_referer TEXT NOT NULL DEFAULT '',
    cover_local_path TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '[]',
    download_status TEXT NOT NULL DEFAULT 'not_downloaded',
    viewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_movies_source_external
    ON movies (source_id, external_id);
CREATE INDEX IF NOT EXISTS idx_movies_status ON movies (download_status);
CREATE INDEX IF NOT EXISTS idx_movies_updated ON movies (updated_at DESC);

CREATE TABLE IF NOT EXISTS magnets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id INTEGER NOT NULL,
    info_hash TEXT NOT NULL,
    magnet_uri TEXT NOT NULL,
    file_name TEXT NOT NULL DEFAULT '',
    size_text TEXT NOT NULL DEFAULT '',
    size_bytes INTEGER NOT NULL DEFAULT 0,
    pushed_count INTEGER NOT NULL DEFAULT 0,
    last_pushed_at TEXT,
    FOREIGN KEY (movie_id) REFERENCES movies(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_magnets_info_hash ON magnets (info_hash);
CREATE UNIQUE INDEX IF NOT EXISTS idx_magnets_movie_hash ON magnets (movie_id, info_hash);

CREATE TABLE IF NOT EXISTS movie_images (
    movie_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    local_path TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    content_type TEXT NOT NULL DEFAULT 'image/jpeg',
    created_at TEXT NOT NULL,
    PRIMARY KEY (movie_id, idx),
    FOREIGN KEY (movie_id) REFERENCES movies(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_movie_images_movie ON movie_images (movie_id, idx);

CREATE TABLE IF NOT EXISTS download_tasks (
    id TEXT PRIMARY KEY,
    movie_id INTEGER NOT NULL,
    magnet_id INTEGER NOT NULL,
    info_hash TEXT NOT NULL,
    downloader_id TEXT NOT NULL,
    external_task_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (movie_id) REFERENCES movies(id) ON DELETE CASCADE,
    FOREIGN KEY (magnet_id) REFERENCES magnets(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_download_tasks_movie ON download_tasks (movie_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_download_tasks_hash ON download_tasks (info_hash);

CREATE TABLE IF NOT EXISTS custom_sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    definition_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- 已物理删除影片的墓碑：采集时据此跳过，避免删掉的条目被再次采集入库
CREATE TABLE IF NOT EXISTS deleted_movies (
    source_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    -- 番号：跨采集源识别同一部影片，比外部 ID 更准确
    code TEXT NOT NULL DEFAULT '',
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (source_id, external_id)
);

-- 自定义采集源的采集日志：每个源只保留最近若干条（默认 10 条）
CREATE TABLE IF NOT EXISTS custom_scrape_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ok',
    list_item_count INTEGER NOT NULL DEFAULT 0,
    saved_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    tombstone_skipped INTEGER NOT NULL DEFAULT 0,
    no_magnet_skipped INTEGER NOT NULL DEFAULT 0,
    detail_failed_count INTEGER NOT NULL DEFAULT 0,
    message TEXT NOT NULL DEFAULT '',
    logs_json TEXT NOT NULL DEFAULT '[]'
);

CREATE INDEX IF NOT EXISTS idx_custom_scrape_logs_source
    ON custom_scrape_logs (source_id, id DESC);

-- 采集失败条目队列：详情补抓/入库失败的条目单独留痕，支持“只重试失败条目”
CREATE TABLE IF NOT EXISTS scrape_failures (
    source_id TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    -- 番号：放弃重试写墓碑时一并带上，便于跨源识别
    code TEXT NOT NULL DEFAULT '',
    detail_url TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 1,
    first_failed_at TEXT NOT NULL,
    last_attempt_at TEXT NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source_id, external_id)
);

CREATE INDEX IF NOT EXISTS idx_scrape_failures_source
    ON scrape_failures (source_id, resolved, last_attempt_at DESC);
"""

MOVIE_MIGRATIONS = (
    ("code", "TEXT NOT NULL DEFAULT ''"),
    ("release_date", "TEXT NOT NULL DEFAULT ''"),
    ("duration", "TEXT NOT NULL DEFAULT ''"),
    ("studio", "TEXT NOT NULL DEFAULT ''"),
    ("rating", "TEXT NOT NULL DEFAULT ''"),
    ("rating_score", "REAL NOT NULL DEFAULT 0.0"),
    ("actors", "TEXT NOT NULL DEFAULT '[]'"),
    ("viewed_at", "TEXT"),
)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class Database:
    """Thread-safe lightweight SQLite wrapper with schema migration."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.session() as conn:
            conn.executescript(SCHEMA_SQL)
            existing_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(movies)").fetchall()
            }
            for col_name, col_def in MOVIE_MIGRATIONS:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE movies ADD COLUMN {col_name} {col_def}")
            # 老库补列：墓碑与失败队列都要存番号
            for table, columns in (
                ("deleted_movies", (("code", "TEXT NOT NULL DEFAULT ''"),)),
                ("scrape_failures", (("code", "TEXT NOT NULL DEFAULT ''"),)),
            ):
                table_cols = {
                    row["name"]
                    for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                for col_name, col_def in columns:
                    if col_name not in table_cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")
            # 历史数据番号统一大写：老版本按站点原始写法入库，可能全是小写。
            # 幂等（只更新确实是小写的行），每次启动跑一遍即可完成存量纠正。
            for table in ("movies", "deleted_movies", "scrape_failures"):
                conn.execute(
                    f"UPDATE {table} SET code = UPPER(code) "
                    "WHERE code != '' AND code != UPPER(code)"
                )

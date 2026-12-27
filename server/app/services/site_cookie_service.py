"""按站点保存并自动匹配采集 Cookie。"""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any
from urllib.parse import urlsplit

from ..db import Database, utc_now_iso


def normalize_cookie_domain(value: str) -> str:
    """把网址或域名归一成主机名；www 前缀不影响站点匹配。"""
    raw = (value or "").strip()
    if not raw:
        raise ValueError("站点域名不能为空")
    parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not host or any(ch.isspace() for ch in host):
        raise ValueError("站点域名格式不正确，可填 example.com 或完整网址")
    return host


def parse_cookie_header(raw: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in (raw or "").split(";"):
        name, sep, value = part.partition("=")
        if sep and name.strip():
            cookies[name.strip()] = value.strip()
    return cookies


class SiteCookieService:
    def __init__(self, db: Database) -> None:
        self.db = db

    @staticmethod
    def _out(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"] or "",
            "domain": row["domain"],
            "cookie": row["cookie"],
            "enabled": bool(row["enabled"]),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    @staticmethod
    def _validated(payload: Any) -> tuple[str, str, str, bool]:
        domain = normalize_cookie_domain(payload.domain)
        cookie = payload.cookie.strip()
        if not parse_cookie_header(cookie):
            raise ValueError("Cookie 格式不正确，请填写 name=value; name2=value2")
        return payload.name.strip(), domain, cookie, bool(payload.enabled)

    def list(self) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT * FROM site_cookies ORDER BY domain, created_at"
            ).fetchall()
        return [self._out(row) for row in rows]

    def create(self, payload: Any) -> dict[str, Any]:
        name, domain, cookie, enabled = self._validated(payload)
        now = utc_now_iso()
        item_id = uuid.uuid4().hex
        try:
            with self.db.session() as conn:
                conn.execute(
                    "INSERT INTO site_cookies "
                    "(id, name, domain, cookie, enabled, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (item_id, name, domain, cookie, int(enabled), now, now),
                )
                row = conn.execute(
                    "SELECT * FROM site_cookies WHERE id = ?", (item_id,)
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"站点 {domain} 已存在，请直接编辑原记录") from exc
        return self._out(row)

    def update(self, item_id: str, payload: Any) -> dict[str, Any]:
        name, domain, cookie, enabled = self._validated(payload)
        try:
            with self.db.session() as conn:
                cursor = conn.execute(
                    "UPDATE site_cookies SET name = ?, domain = ?, cookie = ?, enabled = ?, "
                    "updated_at = ? WHERE id = ?",
                    (name, domain, cookie, int(enabled), utc_now_iso(), item_id),
                )
                if cursor.rowcount == 0:
                    raise ValueError("Cookie 记录不存在")
                row = conn.execute(
                    "SELECT * FROM site_cookies WHERE id = ?", (item_id,)
                ).fetchone()
        except sqlite3.IntegrityError as exc:
            raise ValueError(f"站点 {domain} 已存在") from exc
        return self._out(row)

    def delete(self, item_id: str) -> bool:
        with self.db.session() as conn:
            cursor = conn.execute("DELETE FROM site_cookies WHERE id = ?", (item_id,))
        return cursor.rowcount > 0

    def cookies_for_url(self, url: str) -> dict[str, str]:
        """取域名匹配最长的一条；没有匹配或记录已停用就返回空。"""
        try:
            host = normalize_cookie_domain(url)
        except ValueError:
            return {}
        with self.db.session() as conn:
            rows = conn.execute(
                "SELECT domain, cookie FROM site_cookies WHERE enabled = 1"
            ).fetchall()
        matches = [
            row
            for row in rows
            if host == row["domain"] or host.endswith(f".{row['domain']}")
        ]
        if not matches:
            return {}
        best = max(matches, key=lambda row: len(row["domain"]))
        return parse_cookie_header(best["cookie"])

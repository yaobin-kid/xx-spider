"""Local filesystem storage for covers and offline movie detail HTML snapshots."""

from __future__ import annotations

import hashlib
import mimetypes
import re
from datetime import datetime, timezone
from pathlib import Path

from ..config import Settings

SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sniff_image_mime(data: bytes) -> str | None:
    """按文件头判断真实图片类型。

    部分图床返回 application/octet-stream 甚至错误的 Content-Type，
    直接按响应头保存会导致扩展名/响应类型不对，这里以字节特征为准。
    """
    if not data:
        return None
    head = data[:16]
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:8] == b"ftyp" and b"avif" in head[8:16]:
        return "image/avif"
    return None


def _safe_segment(raw: str, fallback: str = "item") -> str:
    cleaned = SAFE_SEGMENT_RE.sub("_", raw.strip()).strip("._-")
    return cleaned[:96] if cleaned else fallback


def _guess_image_ext(content_type: str | None, url: str) -> str:
    if content_type:
        ctype = content_type.split(";")[0].strip().lower()
        mapping = {
            "image/jpeg": ".jpg",
            "image/jpg": ".jpg",
            "image/png": ".png",
            "image/webp": ".webp",
            "image/gif": ".gif",
            "image/avif": ".avif",
        }
        if ctype in mapping:
            return mapping[ctype]
        guessed = mimetypes.guess_extension(ctype)
        if guessed in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            return ".jpg" if guessed == ".jpeg" else guessed
    lower_url = url.split("?")[0].lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if lower_url.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ".jpg"


class StorageService:
    """Persists covers and detail HTML snapshots under data/ with safe relative paths."""

    def __init__(self, settings: Settings) -> None:
        self.data_dir = settings.data_dir.resolve()
        self.covers_dir = settings.covers_dir.resolve()
        self.details_dir = settings.details_dir.resolve()
        self.covers_dir.mkdir(parents=True, exist_ok=True)
        self.details_dir.mkdir(parents=True, exist_ok=True)

    def resolve_relative(self, relative_path: str) -> Path | None:
        """Resolve a stored relative path safely within data_dir."""
        if not relative_path:
            return None
        candidate = (self.data_dir / relative_path).resolve()
        try:
            candidate.relative_to(self.data_dir)
        except ValueError:
            return None
        return candidate

    def has_file(self, relative_path: str) -> bool:
        resolved = self.resolve_relative(relative_path)
        return bool(resolved and resolved.is_file())

    def delete_file(self, relative_path: str) -> None:
        resolved = self.resolve_relative(relative_path)
        if not resolved or not resolved.is_file():
            return
        try:
            resolved.unlink()
        except OSError:
            pass

    def save_cover_bytes(
        self,
        *,
        source_id: str,
        external_id: str,
        data: bytes,
        content_type: str | None = None,
        cover_url: str = "",
    ) -> str:
        """Save cover image bytes under data/covers/{source_id}/{YYYY}/{MM}/{id_or_hash}.ext."""
        now = datetime.now(timezone.utc)
        safe_source = _safe_segment(source_id, "default")
        safe_id = _safe_segment(external_id, "")
        if not safe_id:
            safe_id = hashlib.sha1(cover_url.encode("utf-8")).hexdigest()[:16]
        # 以字节特征优先，避免 octet-stream / 错误 Content-Type 导致扩展名判断失误
        ext = _guess_image_ext(sniff_image_mime(data) or content_type, cover_url)
        target_dir = self.covers_dir / safe_source / f"{now.year:04d}" / f"{now.month:02d}"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / f"{safe_id}{ext}"
        target_file.write_bytes(data)
        return target_file.relative_to(self.data_dir).as_posix()

    def save_detail_html(
        self,
        *,
        source_id: str,
        external_id: str,
        html_content: str,
    ) -> str:
        """Save detail page HTML under data/details/{source_id}/{YYYY}/{MM}/{external_id}.html."""
        now = datetime.now(timezone.utc)
        safe_source = _safe_segment(source_id, "default")
        safe_id = _safe_segment(external_id, "detail")
        target_dir = self.details_dir / safe_source / f"{now.year:04d}" / f"{now.month:02d}"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / f"{safe_id}.html"
        target_file.write_text(html_content, encoding="utf-8")
        return target_file.relative_to(self.data_dir).as_posix()

    def read_cover(self, relative_path: str) -> tuple[bytes, str] | None:
        resolved = self.resolve_relative(relative_path)
        if not resolved or not resolved.is_file():
            return None
        data = resolved.read_bytes()
        ctype, _ = mimetypes.guess_type(str(resolved))
        return data, sniff_image_mime(data) or ctype or "image/jpeg"

    def save_gallery_bytes(
        self,
        *,
        source_id: str,
        external_id: str,
        index: int,
        data: bytes,
        content_type: str | None = None,
        image_url: str = "",
    ) -> str:
        """Save one detail gallery image under data/gallery/{source}/{YYYY}/{MM}/."""
        now = datetime.now(timezone.utc)
        safe_source = _safe_segment(source_id, "default")
        safe_id = _safe_segment(external_id, "")
        if not safe_id:
            safe_id = hashlib.sha1(image_url.encode("utf-8")).hexdigest()[:16]
        ext = _guess_image_ext(sniff_image_mime(data) or content_type, image_url)
        target_dir = self.data_dir / "gallery" / safe_source / f"{now.year:04d}" / f"{now.month:02d}"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / f"{safe_id}_{index:02d}{ext}"
        target_file.write_bytes(data)
        return target_file.relative_to(self.data_dir).as_posix()

    def read_detail_html(self, relative_path: str) -> str | None:
        resolved = self.resolve_relative(relative_path)
        if not resolved or not resolved.is_file():
            return None
        return resolved.read_text(encoding="utf-8", errors="replace")

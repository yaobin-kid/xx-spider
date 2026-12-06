"""Application configuration and filesystem path resolution."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    """Core server configuration loaded from environment variables."""

    repo_root: Path
    data_dir: Path
    db_path: Path
    covers_dir: Path
    details_dir: Path
    plugins_dir: Path
    web_dist_dir: Path
    secret_key: str
    token_ttl_seconds: int
    default_admin_user: str
    default_admin_password: str
    enable_scheduler: bool = True


def _load_or_create_secret(db_dir: Path) -> str:
    env_secret = os.environ.get("AVSPIDER_SECRET_KEY", "").strip()
    if env_secret:
        return env_secret
    db_dir.mkdir(parents=True, exist_ok=True)
    secret_file = db_dir / ".secret_key"
    if secret_file.exists():
        val = secret_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    val = secrets.token_urlsafe(48)
    secret_file.write_text(val, encoding="utf-8")
    return val


def load_settings() -> Settings:
    """Build settings instance from environment with sensible local defaults."""
    repo_root = _default_repo_root()
    env_file = repo_root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)
    data_dir = Path(os.environ.get("AVSPIDER_DATA_DIR", str(repo_root / "data"))).resolve()
    db_dir = data_dir / "db"
    db_path = Path(os.environ.get("AVSPIDER_DB_PATH", str(db_dir / "avspider.db"))).resolve()
    covers_dir = data_dir / "covers"
    details_dir = data_dir / "details"
    plugins_dir = Path(
        os.environ.get("AVSPIDER_PLUGINS_DIR", str(Path(__file__).resolve().parents[1] / "plugins"))
    ).resolve()
    web_dist_dir = Path(
        os.environ.get("AVSPIDER_WEB_DIST_DIR", str(repo_root / "web" / "dist"))
    ).resolve()

    for d in (data_dir, db_dir, covers_dir, details_dir):
        d.mkdir(parents=True, exist_ok=True)

    return Settings(
        repo_root=repo_root,
        data_dir=data_dir,
        db_path=db_path,
        covers_dir=covers_dir,
        details_dir=details_dir,
        plugins_dir=plugins_dir,
        web_dist_dir=web_dist_dir,
        secret_key=_load_or_create_secret(db_dir),
        token_ttl_seconds=int(os.environ.get("AVSPIDER_TOKEN_TTL_HOURS", "168")) * 3600,
        default_admin_user=os.environ.get("AVSPIDER_ADMIN_USER", "admin"),
        default_admin_password=os.environ.get("AVSPIDER_ADMIN_PASSWORD", "admin123"),
    )

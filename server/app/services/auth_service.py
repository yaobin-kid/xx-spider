"""Authentication, session management, and password security service."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from ..config import Settings
from ..db import Database, utc_now_iso
from ..models import LoginResponse, UserInfo
from ..security import create_access_token, hash_password, verify_access_token, verify_password


class AuthError(Exception):
    """Raised when authentication or authorization fails."""


class AuthService:
    """Manages user accounts, hashed passwords, and revocable Bearer sessions."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.ensure_default_admin()

    def ensure_default_admin(self) -> None:
        """Create the initial admin account if no users exist yet."""
        with self.db.session() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            if row and int(row["cnt"]) > 0:
                return
            now = utc_now_iso()
            conn.execute(
                """
                INSERT INTO users (username, password_hash, role, created_at, updated_at)
                VALUES (?, ?, 'admin', ?, ?)
                """,
                (
                    self.settings.default_admin_user,
                    hash_password(self.settings.default_admin_password),
                    now,
                    now,
                ),
            )

    def login(self, username: str, password: str) -> LoginResponse:
        """Validate credentials and issue a signed, session-tracked Bearer token."""
        with self.db.session() as conn:
            user = conn.execute(
                "SELECT id, username, password_hash, role FROM users WHERE username = ?",
                (username.strip(),),
            ).fetchone()
            if not user or not verify_password(password, user["password_hash"]):
                raise AuthError("用户名或密码错误")

            jti = secrets.token_urlsafe(24)
            now_dt = datetime.now(timezone.utc)
            expires_dt = now_dt + timedelta(seconds=self.settings.token_ttl_seconds)
            conn.execute(
                """
                INSERT INTO sessions (id, user_id, expires_at, revoked_at, created_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (jti, int(user["id"]), expires_dt.isoformat(), now_dt.isoformat()),
            )
            token = create_access_token(
                user_id=int(user["id"]),
                username=user["username"],
                role=user["role"],
                jti=jti,
                secret_key=self.settings.secret_key,
                ttl_seconds=self.settings.token_ttl_seconds,
            )
            return LoginResponse(
                token=token,
                expiresAt=expires_dt.isoformat(),
                user=UserInfo(
                    id=int(user["id"]),
                    username=user["username"],
                    role=user["role"],
                ),
            )

    def authenticate_token(self, token: str) -> tuple[UserInfo, str]:
        """Verify Bearer token signature, expiration, and session revocation status."""
        payload = verify_access_token(token, self.settings.secret_key)
        if not payload:
            raise AuthError("登录令牌无效或已过期")

        jti = str(payload.get("jti", ""))
        user_id = int(payload.get("sub", 0))
        with self.db.session() as conn:
            row = conn.execute(
                """
                SELECT s.id AS jti, s.expires_at, s.revoked_at, u.id, u.username, u.role
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.id = ? AND s.user_id = ?
                """,
                (jti, user_id),
            ).fetchone()
            if not row or row["revoked_at"] is not None:
                raise AuthError("会话已退出或失效，请重新登录")
            if datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
                raise AuthError("会话已过期，请重新登录")
            return (
                UserInfo(id=int(row["id"]), username=row["username"], role=row["role"]),
                jti,
            )

    def logout(self, jti: str) -> None:
        """Revoke the current token session."""
        with self.db.session() as conn:
            conn.execute(
                "UPDATE sessions SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (utc_now_iso(), jti),
            )

    def change_password(
        self, user_id: int, old_password: str, new_password: str, current_jti: str
    ) -> None:
        """Update user password and revoke all other active sessions."""
        with self.db.session() as conn:
            user = conn.execute(
                "SELECT id, password_hash FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if not user or not verify_password(old_password, user["password_hash"]):
                raise AuthError("原密码不正确")
            now = utc_now_iso()
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (hash_password(new_password), now, user_id),
            )
            conn.execute(
                """
                UPDATE sessions SET revoked_at = ?
                WHERE user_id = ? AND id != ? AND revoked_at IS NULL
                """,
                (now, user_id, current_jti),
            )

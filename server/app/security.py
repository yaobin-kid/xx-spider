"""Password hashing, signed Bearer tokens, and secret redaction utilities."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any
from urllib.parse import urlsplit, urlunsplit

PBKDF2_ITERATIONS = 260_000
MASKED_SECRET = "******"
SENSITIVE_KEYS = {
    "password",
    "pass",
    "secret",
    "rpcSecret",
    "token",
    "apiKey",
    "cookies",
    "cookie",
    "solverUrl",
    "proxyUrl",
}


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with random salt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${_b64url_encode(salt)}${_b64url_encode(digest)}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 hash."""
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iterations = int(parts[1])
        salt = _b64url_decode(parts[2])
        expected = _b64url_decode(parts[3])
    except Exception:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def create_access_token(
    *,
    user_id: int,
    username: str,
    role: str,
    jti: str,
    secret_key: str,
    ttl_seconds: int,
) -> str:
    """Create an HMAC-SHA256 signed Bearer token."""
    now = int(time.time())
    payload = {
        "sub": user_id,
        "username": username,
        "role": role,
        "jti": jti,
        "iat": now,
        "exp": now + ttl_seconds,
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(secret_key.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_access_token(token: str, secret_key: str) -> dict[str, Any] | None:
    """Verify token signature and expiration, returning payload or None."""
    parts = token.split(".")
    if len(parts) != 2:
        return None
    payload_b64, sig_b64 = parts
    expected_sig = hmac.new(
        secret_key.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    try:
        actual_sig = _b64url_decode(sig_b64)
    except Exception:
        return None
    if not hmac.compare_digest(expected_sig, actual_sig):
        return None
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) <= int(time.time()):
        return None
    return payload


def mask_url_credentials(url: str) -> str:
    """Mask userinfo and host details in URLs so secrets never leak to clients."""
    if not url:
        return ""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        masked_host = f"{host[:2]}***{port}" if len(host) > 2 else f"***{port}"
        if parsed.username or parsed.password:
            netloc = f"***:***@{masked_host}"
        else:
            netloc = masked_host
        return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
    except Exception:
        return MASKED_SECRET


def redact_sensitive_config(obj: Any) -> Any:
    """Recursively mask sensitive fields in configuration payloads sent to clients."""
    if isinstance(obj, list):
        return [redact_sensitive_config(item) for item in obj]
    if not isinstance(obj, dict):
        return obj

    out: dict[str, Any] = {}
    for key, value in obj.items():
        if key in ("proxyUrl", "solverUrl") and isinstance(value, str):
            out[f"{key}Configured"] = bool(value.strip())
            out[key] = mask_url_credentials(value) if value.strip() else ""
        elif key == "siteProxies" and isinstance(value, dict):
            out[key] = {
                sk: mask_url_credentials(sv) if isinstance(sv, str) and sv.strip() else ""
                for sk, sv in value.items()
            }
        elif key in SENSITIVE_KEYS:
            if isinstance(value, dict):
                out[f"{key}Configured"] = len(value) > 0
                out[key] = {k: MASKED_SECRET for k in value.keys()}
            else:
                configured = bool(value)
                out[f"{key}Configured"] = configured
                out[key] = MASKED_SECRET if configured else ""
        else:
            out[key] = redact_sensitive_config(value)
    return out


def merge_preserving_secrets(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    """Merge incoming config onto existing config without overwriting secrets with masks."""
    merged = dict(existing)
    for key, value in incoming.items():
        if key.endswith("Configured"):
            continue
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            if key in SENSITIVE_KEYS:
                if all(v == MASKED_SECRET for v in value.values()) and len(value) == len(merged[key]):
                    continue
                cleaned = {}
                for k, v in value.items():
                    cleaned[k] = merged[key].get(k, "") if v == MASKED_SECRET else v
                merged[key] = cleaned
            elif key == "siteProxies":
                cleaned_proxies = {}
                for k, v in value.items():
                    if isinstance(v, str) and "***" in v and k in merged[key]:
                        cleaned_proxies[k] = merged[key][k]
                    else:
                        cleaned_proxies[k] = v
                merged[key] = cleaned_proxies
            else:
                merged[key] = merge_preserving_secrets(merged[key], value)
        elif key in SENSITIVE_KEYS and isinstance(value, str):
            if value == MASKED_SECRET or (
                key in ("proxyUrl", "solverUrl") and "***" in value
            ):
                continue
            merged[key] = value
        else:
            merged[key] = value
    return merged

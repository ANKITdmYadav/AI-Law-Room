"""JWT generation, signature/expiration verification, and MongoDB session revocation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from typing import Any
import uuid

from bson import ObjectId
from bson.errors import InvalidId
import jwt
from pymongo.collection import Collection
import streamlit as st

from database.mongodb import get_sessions_collection

DEFAULT_ALGORITHM = "HS256"
DEFAULT_EXPIRE_MINUTES = 30


def _read_jwt_config() -> tuple[str, str, int]:
    """Read JWT secret, algorithm, and expiration minutes from secrets or env."""
    secret_key = ""
    algorithm = DEFAULT_ALGORITHM
    expire_minutes = DEFAULT_EXPIRE_MINUTES

    try:
        if "jwt" in st.secrets:
            jwt_secrets = st.secrets["jwt"]
            secret_key = str(jwt_secrets.get("secret_key", "")).strip()
            algorithm = (
                str(jwt_secrets.get("algorithm", DEFAULT_ALGORITHM)).strip()
                or DEFAULT_ALGORITHM
            )
            expire_minutes = int(
                jwt_secrets.get("access_token_expire_minutes", DEFAULT_EXPIRE_MINUTES)
            )
    except Exception:
        pass

    if not secret_key:
        secret_key = (os.getenv("JWT_SECRET_KEY") or "").strip()

    if not secret_key or "YOUR_RANDOM_JWT_SECRET" in secret_key:
        raise ValueError(
            "JWT signing secret is not configured. Set [jwt].secret_key in .streamlit/secrets.toml."
        )
    if expire_minutes <= 0:
        raise ValueError("JWT access_token_expire_minutes must be a positive integer.")

    return secret_key, algorithm, expire_minutes


def _resolve_sessions_collection(
    sessions_col: Collection[Any] | None,
) -> Collection[Any]:
    """Return the supplied sessions collection or obtain the default one."""
    return sessions_col if sessions_col is not None else get_sessions_collection()


def _as_utc(dt: datetime) -> datetime:
    """Normalize a datetime to timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def create_access_token(
    user_id: str | ObjectId,
    sessions_col: Collection[Any] | None = None,
    secret_key: str | None = None,
    algorithm: str | None = None,
    expire_minutes: int | None = None,
) -> tuple[str, dict[str, Any]]:
    """Generate a signed application JWT and persist a session record in MongoDB.

    Never stores the raw JWT string in MongoDB.
    """
    cfg_secret, cfg_alg, cfg_exp = _read_jwt_config() if secret_key is None else (
        secret_key,
        algorithm or DEFAULT_ALGORITHM,
        expire_minutes if expire_minutes is not None else DEFAULT_EXPIRE_MINUTES,
    )
    resolved_secret = secret_key if secret_key is not None else cfg_secret
    resolved_alg = algorithm or cfg_alg
    resolved_exp = expire_minutes if expire_minutes is not None else cfg_exp

    try:
        user_oid = user_id if isinstance(user_id, ObjectId) else ObjectId(str(user_id))
    except (InvalidId, TypeError) as exc:
        raise ValueError("Invalid MongoDB user_id for JWT creation.") from exc

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=resolved_exp)
    jti = str(uuid.uuid4())

    payload = {
        "sub": str(user_oid),
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }

    token = jwt.encode(payload, resolved_secret, algorithm=resolved_alg)
    if isinstance(token, bytes):
        token = token.decode("utf-8")

    session_doc: dict[str, Any] = {
        "jti": jti,
        "user_id": user_oid,
        "is_revoked": False,
        "created_at": now,
        "expires_at": expires_at,
    }

    col = _resolve_sessions_collection(sessions_col)
    col.insert_one(session_doc)

    return token, session_doc


def verify_access_token(
    token: str,
    sessions_col: Collection[Any] | None = None,
    secret_key: str | None = None,
    algorithm: str | None = None,
) -> tuple[bool, dict[str, Any] | None, str | None]:
    """Verify JWT signature, claims, expiration, and MongoDB session revocation status."""
    if not token or not isinstance(token, str):
        return False, None, "Missing authentication token."

    try:
        if secret_key is None:
            resolved_secret, resolved_alg, _ = _read_jwt_config()
        else:
            resolved_secret = secret_key
            resolved_alg = algorithm or DEFAULT_ALGORITHM
    except ValueError as exc:
        return False, None, str(exc)

    try:
        payload = jwt.decode(
            token,
            resolved_secret,
            algorithms=[resolved_alg],
            options={"require": ["sub", "jti", "iat", "exp"]},
        )
    except jwt.ExpiredSignatureError:
        return False, None, "Authentication token has expired."
    except jwt.InvalidTokenError:
        return False, None, "Invalid authentication token."

    jti = payload.get("jti")
    sub = payload.get("sub")
    if not jti or not sub:
        return False, None, "Token is missing required claims."

    col = _resolve_sessions_collection(sessions_col)
    session = col.find_one({"jti": str(jti)})
    if session is None:
        return False, None, "Session record does not exist."

    if session.get("is_revoked", False):
        return False, None, "Session has been revoked."

    if str(session.get("user_id")) != str(sub):
        return False, None, "Session does not match token subject."

    expires_at = session.get("expires_at")
    if not isinstance(expires_at, datetime):
        return False, None, "Session expiration metadata is invalid."

    if _as_utc(expires_at) <= datetime.now(timezone.utc):
        return False, None, "Session has expired."

    return True, payload, None


def revoke_session_by_jti(
    jti: str,
    sessions_col: Collection[Any] | None = None,
) -> bool:
    """Revoke a session in MongoDB by its unique `jti` identifier."""
    if not jti:
        return False
    col = _resolve_sessions_collection(sessions_col)
    result = col.update_one(
        {"jti": str(jti)},
        {"$set": {"is_revoked": True}},
    )
    return result.matched_count > 0


def revoke_access_token(
    token: str,
    sessions_col: Collection[Any] | None = None,
    secret_key: str | None = None,
    algorithm: str | None = None,
) -> bool:
    """Verify token signature (ignoring expiration) and revoke its session in MongoDB."""
    if not token or not isinstance(token, str):
        return False

    try:
        if secret_key is None:
            resolved_secret, resolved_alg, _ = _read_jwt_config()
        else:
            resolved_secret = secret_key
            resolved_alg = algorithm or DEFAULT_ALGORITHM
        payload = jwt.decode(
            token,
            resolved_secret,
            algorithms=[resolved_alg],
            options={"verify_exp": False, "require": ["jti"]},
        )
    except (ValueError, jwt.InvalidTokenError):
        return False

    jti = payload.get("jti")
    if not jti:
        return False

    return revoke_session_by_jti(str(jti), sessions_col=sessions_col)

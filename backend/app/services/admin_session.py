from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Request, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import AdminSession

SESSION_TOKEN_BYTES = 48
CSRF_TOKEN_BYTES = 32


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _new_token(nbytes: int) -> str:
    return secrets.token_urlsafe(nbytes)


def _client_ip_hash(request: Request | None) -> str:
    host = request.client.host if request and request.client else "unknown"
    return hashlib.sha256(f"admin-session:{host}".encode("utf-8")).hexdigest()


def _cookie_kwargs(request: Request | None = None) -> dict:
    secure = settings.APP_ENV == "production"
    # Cross-origin admin SPA <-> API requires SameSite=None; Secure in production.
    # In local development, Lax is safer and works on localhost HTTP.
    samesite = "none" if secure else "lax"
    return {
        "httponly": True,
        "secure": secure,
        "samesite": samesite,
        "path": "/",
    }


def set_session_cookies(
    response: Response, raw_session_token: str, csrf_token: str, request: Request | None = None
) -> None:
    max_age = int(settings.ADMIN_SESSION_TTL_HOURS) * 3600
    kwargs = _cookie_kwargs(request)
    response.set_cookie(
        settings.ADMIN_SESSION_COOKIE,
        raw_session_token,
        max_age=max_age,
        **kwargs,
    )
    # CSRF cookie is readable by frontend JS (not HttpOnly) so it can be sent as header.
    csrf_kwargs = dict(kwargs)
    csrf_kwargs["httponly"] = False
    response.set_cookie(
        settings.ADMIN_CSRF_COOKIE,
        csrf_token,
        max_age=max_age,
        **csrf_kwargs,
    )


def clear_session_cookies(response: Response, request: Request | None = None) -> None:
    kwargs = _cookie_kwargs(request)
    csrf_kwargs = dict(kwargs)
    csrf_kwargs["httponly"] = False
    response.delete_cookie(settings.ADMIN_SESSION_COOKIE, path="/")
    response.delete_cookie(settings.ADMIN_CSRF_COOKIE, path="/")
    # Also attempt delete with current kwargs for browser strictness.
    response.delete_cookie(settings.ADMIN_SESSION_COOKIE, **kwargs)
    response.delete_cookie(settings.ADMIN_CSRF_COOKIE, **csrf_kwargs)


async def create_admin_session(
    db: AsyncSession,
    *,
    admin_id: int,
    auth_method: str,
    request: Request | None = None,
) -> tuple[str, str, AdminSession]:
    raw_token = _new_token(SESSION_TOKEN_BYTES)
    csrf_token = _new_token(CSRF_TOKEN_BYTES)
    now = utcnow()
    expires_at = now + timedelta(hours=max(1, int(settings.ADMIN_SESSION_TTL_HOURS)))
    session = AdminSession(
        token_hash=_hash_token(raw_token),
        csrf_token=csrf_token,
        admin_id=admin_id,
        auth_method=auth_method,
        ip_hash=_client_ip_hash(request),
        user_agent=((request.headers.get("user-agent") if request else "") or "")[:400],
        is_revoked=False,
        expires_at=expires_at,
        last_seen_at=now,
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return raw_token, csrf_token, session


async def get_session_by_raw_token(
    db: AsyncSession, raw_token: str | None
) -> AdminSession | None:
    if not raw_token:
        return None
    token_hash = _hash_token(raw_token)
    now = utcnow()
    session = await db.scalar(
        select(AdminSession).where(
            AdminSession.token_hash == token_hash,
            AdminSession.is_revoked.is_(False),
            AdminSession.expires_at > now,
        )
    )
    return session


async def revoke_session(db: AsyncSession, raw_token: str | None) -> bool:
    if not raw_token:
        return False
    token_hash = _hash_token(raw_token)
    session = await db.scalar(
        select(AdminSession).where(AdminSession.token_hash == token_hash)
    )
    if session is None:
        return False
    if not session.is_revoked:
        session.is_revoked = True
        session.revoked_at = utcnow()
        await db.commit()
    return True


async def revoke_all_sessions(db: AsyncSession, admin_id: int | None = None) -> int:
    stmt = update(AdminSession).where(AdminSession.is_revoked.is_(False))
    if admin_id is not None:
        stmt = stmt.where(AdminSession.admin_id == admin_id)
    stmt = stmt.values(is_revoked=True, revoked_at=utcnow())
    result = await db.execute(stmt)
    await db.commit()
    return int(result.rowcount or 0)


def request_csrf_token(request: Request) -> str | None:
    # Only accept CSRF token from explicit header. Cookie is readable by JS
    # for double-submit convenience, but accepting it from cookie would defeat CSRF.
    header_name = settings.ADMIN_CSRF_HEADER
    value = request.headers.get(header_name)
    return value.strip() if value else None


def bearer_token(request: Request) -> str | None:
    auth = (request.headers.get("Authorization") or "").strip()
    if not auth:
        return None
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def csrf_valid(request: Request, session: AdminSession) -> bool:
    # Telegram initData header auth is not cookie-based CSRF; only session cookie auth needs CSRF.
    supplied = request_csrf_token(request)
    if not supplied or not session.csrf_token:
        return False
    return hmac.compare_digest(supplied, session.csrf_token)


def is_unsafe_method(method: str) -> bool:
    return method.upper() in {"POST", "PUT", "PATCH", "DELETE"}
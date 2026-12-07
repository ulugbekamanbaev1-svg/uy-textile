import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.services import admin_session as admin_session_service
from app.services.rate_limit import admin_auth_limiter, client_key, telegram_auth_limiter
from app.services.telegram_auth import require_admin, verify_admin_password, verify_telegram_init_data
from app.services.telegram_users import upsert_telegram_user

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
logger = logging.getLogger(__name__)


class TelegramAuthPayload(BaseModel):
    initData: str


@router.post("/telegram")
async def telegram_login(
    payload: TelegramAuthPayload,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    ip = request.client.host if request.client else None
    if not telegram_auth_limiter.allow(client_key(ip, "telegram-auth")):
        raise HTTPException(status_code=429, detail="Слишком много попыток авторизации")

    if not payload.initData:
        raise HTTPException(
            status_code=400,
            detail="Telegram initData is required",
        )

    telegram_user = verify_telegram_init_data(payload.initData)
    telegram_id = telegram_user.get("id")

    if not telegram_id:
        raise HTTPException(
            status_code=401,
            detail="Telegram user ID is missing",
        )

    user = await upsert_telegram_user(
        db,
        telegram_id=int(telegram_id),
        first_name=telegram_user.get("first_name", "") or "",
        last_name=telegram_user.get("last_name", "") or "",
        username=telegram_user.get("username"),
        language_code=telegram_user.get("language_code"),
        source="mini_app",
        event="mini_app_auth",
    )

    return {
        "success": True,
        "message": "Telegram authentication successful",
        "user": {
            "id": user.id,
            "telegram_id": user.telegram_id,
            "first_name": user.first_name,
            "username": user.username,
        },
    }


class AdminLoginPayload(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AdminTelegramLoginPayload(BaseModel):
    initData: str = Field(min_length=1, max_length=8192)


def _admin_password_ok(password: str) -> bool:
    return verify_admin_password(password)


@router.post("/admin/login")
async def admin_login(
    payload: AdminLoginPayload,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    ip = request.client.host if request.client else None
    limiter_key = client_key(ip, "admin-login")
    if not admin_auth_limiter.allow(limiter_key):
        logger.warning("security.admin_login_rate_limited ip=%s", ip or "unknown")
        raise HTTPException(status_code=429, detail="Слишком много попыток входа")

    if not _admin_password_ok(payload.password):
        logger.warning("security.admin_login_failed ip=%s", ip or "unknown")
        raise HTTPException(status_code=401, detail="Неверный пароль")

    raw_token, csrf_token, session = await admin_session_service.create_admin_session(
        db,
        admin_id=0,
        auth_method="password",
        request=request,
    )
    admin_session_service.set_session_cookies(response, raw_token, csrf_token, request=request)
    logger.info("security.admin_login_success ip=%s", ip or "unknown")
    return {
        "ok": True,
        "authenticated": True,
        "admin_id": 0,
        "auth_method": "password",
        "csrf_token": csrf_token,
        "session_token": raw_token,
        "expires_at": session.expires_at.isoformat() if session.expires_at else None,
    }


@router.post("/admin/telegram-login")
async def admin_telegram_login(
    payload: AdminTelegramLoginPayload,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    ip = request.client.host if request.client else None
    limiter_key = client_key(ip, "admin-telegram-login")
    if not telegram_auth_limiter.allow(limiter_key):
        logger.warning("security.admin_telegram_login_rate_limited ip=%s", ip or "unknown")
        raise HTTPException(status_code=429, detail="Слишком много попыток входа")

    try:
        user = verify_telegram_init_data(payload.initData)
    except HTTPException:
        logger.info("security.admin_telegram_login_invalid_init_data has_init_data=%s ip=%s", bool(payload.initData), ip or "unknown")
        raise

    telegram_id = int(user.get("id") or 0)
    from app.services.telegram_auth import is_admin_telegram_id

    logger.info("security.admin_telegram_login_auth_result user_id_present=%s ip=%s", bool(telegram_id), ip or "unknown")
    if not is_admin_telegram_id(telegram_id):
        logger.warning("security.admin_telegram_login_forbidden telegram_id=%s ip=%s", telegram_id, ip or "unknown")
        raise HTTPException(status_code=403, detail="Нет доступа к админке")

    raw_token, csrf_token, session = await admin_session_service.create_admin_session(
        db,
        admin_id=telegram_id,
        auth_method="telegram",
        request=request,
    )
    admin_session_service.set_session_cookies(response, raw_token, csrf_token, request=request)
    logger.info("security.admin_telegram_login_success telegram_id=%s ip=%s", telegram_id, ip or "unknown")
    return {
        "ok": True,
        "authenticated": True,
        "admin_id": telegram_id,
        "auth_method": "telegram",
        "csrf_token": csrf_token,
        "session_token": raw_token,
        "expires_at": session.expires_at.isoformat() if session.expires_at else None,
    }


@router.post("/admin/logout")
async def admin_logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _admin: int = Depends(require_admin),
):
    cookie_token = request.cookies.get(settings.ADMIN_SESSION_COOKIE)
    bearer = admin_session_service.bearer_token(request)
    await admin_session_service.revoke_session(db, cookie_token)
    if bearer and bearer != cookie_token:
        await admin_session_service.revoke_session(db, bearer)
    admin_session_service.clear_session_cookies(response, request=request)
    return {"ok": True}


@router.get("/admin/session")
async def admin_session_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Check Bearer session token first (cross-site/mobile fallback).
    bearer = admin_session_service.bearer_token(request)
    session = await admin_session_service.get_session_by_raw_token(db, bearer)
    if session is not None:
        return {
            "authenticated": True,
            "admin_id": int(session.admin_id or 0),
            "auth_method": session.auth_method,
            "csrf_token": session.csrf_token,
            "expires_at": session.expires_at.isoformat() if session.expires_at else None,
        }

    # Check session cookie.
    raw_token = request.cookies.get(settings.ADMIN_SESSION_COOKIE)
    session = await admin_session_service.get_session_by_raw_token(db, raw_token)
    if session is not None:
        return {
            "authenticated": True,
            "admin_id": int(session.admin_id or 0),
            "auth_method": session.auth_method,
            "csrf_token": session.csrf_token,
            "expires_at": session.expires_at.isoformat() if session.expires_at else None,
        }

    # Fallback: Telegram initData header (Mini App admin)
    init_data = request.headers.get("X-Telegram-Init-Data")
    if init_data:
        try:
            user = verify_telegram_init_data(init_data)
            telegram_id = int(user.get("id") or 0)
            from app.services.telegram_auth import is_admin_telegram_id

            if is_admin_telegram_id(telegram_id):
                return {
                    "authenticated": True,
                    "admin_id": telegram_id,
                    "auth_method": "telegram",
                    "csrf_token": None,
                    "expires_at": None,
                }
            logger.info("security.admin_session_telegram_forbidden telegram_id=%s", telegram_id)
        except HTTPException as err:
            # Invalid/expired signature or malformed initData.
            logger.info("security.admin_session_telegram_invalid status=%s", err.status_code)
        except Exception:
            logger.info("security.admin_session_telegram_invalid status=unknown")

    return {"authenticated": False}

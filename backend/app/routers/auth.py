import logging
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.services import admin_session as admin_session_service
from app.services.rate_limit import admin_auth_limiter, client_key, telegram_auth_limiter
from app.services.telegram_auth import password_matches, require_admin, verify_telegram_init_data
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


def _admin_password_ok(password: str) -> bool:
    expected = settings.ADMIN_PASSWORD or ""
    if settings.APP_ENV == "production" and expected in {"", "admin123"}:
        return False
    if not expected:
        return False
    return secrets.compare_digest(password.encode("utf-8"), expected.encode("utf-8"))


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
        "expires_at": session.expires_at.isoformat() if session.expires_at else None,
    }


@router.post("/admin/logout")
async def admin_logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    _admin: int = Depends(require_admin),
):
    raw_token = request.cookies.get(settings.ADMIN_SESSION_COOKIE)
    await admin_session_service.revoke_session(db, raw_token)
    admin_session_service.clear_session_cookies(response, request=request)
    return {"ok": True}


@router.get("/admin/session")
async def admin_session_status(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    # Check session cookie first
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
            from app.services.telegram_auth import admin_telegram_ids
            if telegram_id in admin_telegram_ids():
                return {
                    "authenticated": True,
                    "admin_id": telegram_id,
                    "auth_method": "telegram",
                    "csrf_token": None,
                    "expires_at": None,
                }
        except Exception:
            pass

    return {"authenticated": False}

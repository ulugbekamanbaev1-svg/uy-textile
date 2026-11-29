from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.rate_limit import client_key, telegram_auth_limiter
from app.services.telegram_auth import verify_telegram_init_data
from app.services.telegram_users import upsert_telegram_user

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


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

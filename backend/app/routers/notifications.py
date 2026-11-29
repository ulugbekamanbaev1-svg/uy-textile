"""Protected admin API for order sounds and Web Push notifications."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.push_notifications import (
    apply_settings_payload,
    delete_device,
    ensure_vapid_keys,
    get_or_create_settings,
    list_devices,
    list_logs,
    register_device,
    resolve_vapid,
    send_manual_notification,
    send_test_notification,
    serialize_settings,
    set_device_active,
)
from app.services.rate_limit import SlidingWindowLimiter, client_key
from app.services.telegram_auth import require_admin

router = APIRouter(
    prefix="/api/notifications",
    tags=["Notifications"],
    dependencies=[Depends(require_admin)],
)

# A stolen admin session must not be able to spam phones/laptops.
test_limiter = SlidingWindowLimiter(limit=5, window_seconds=60)
send_limiter = SlidingWindowLimiter(limit=20, window_seconds=60)
subscribe_limiter = SlidingWindowLimiter(limit=30, window_seconds=60)


def _request_host(request: Request) -> str | None:
    return request.client.host if request.client else None


class NotificationSettingsIn(BaseModel):
    enabled: bool | None = None
    sound_enabled: bool | None = None
    selected_sound: str | None = Field(default=None, max_length=40)
    volume: int | None = Field(default=None, ge=0, le=100)
    notify_new_orders: bool | None = None
    notify_cancelled_orders: bool | None = None
    notify_status_changes: bool | None = None
    repeat_signal: int | None = Field(default=None, ge=1, le=5)
    repeat_interval_seconds: int | None = Field(default=None, ge=5, le=120)


class PushKeysIn(BaseModel):
    p256dh: str = Field(min_length=1, max_length=300)
    auth: str = Field(min_length=1, max_length=200)


class PushSubscribeIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=600)
    keys: PushKeysIn
    device_name: str = Field(default="", max_length=120)
    device_type: str = Field(default="", max_length=20)


class SendNotificationIn(BaseModel):
    title: str = Field(default="Uy Textile", max_length=180)
    message: str = Field(default="", max_length=900)


class OrderEventIn(BaseModel):
    order_id: int = Field(ge=1)


class OrderStatusEventIn(BaseModel):
    order_id: int = Field(ge=1)
    status: str = Field(pattern="^(new|confirmed|delivering|done|cancelled)$")


@router.get("/settings")
async def get_settings(db: AsyncSession = Depends(get_db)):
    row = await get_or_create_settings(db)
    public_key, _private_key, source = await ensure_vapid_keys(db, row)
    return serialize_settings(row, public_key, source)


@router.put("/settings")
async def update_settings(
    payload: NotificationSettingsIn,
    db: AsyncSession = Depends(get_db),
):
    row = await get_or_create_settings(db)
    apply_settings_payload(row, payload.model_dump(exclude_unset=True))
    await db.commit()
    await db.refresh(row)
    public_key, _private_key, source = await ensure_vapid_keys(db, row)
    return serialize_settings(row, public_key, source)


@router.get("/vapid-public-key")
async def vapid_public_key(db: AsyncSession = Depends(get_db)):
    public_key, _vapid = await resolve_vapid(db)
    return {"public_key": public_key}


@router.get("/sounds")
async def sounds():
    from app.services.push_notifications import sound_catalog

    return {"sounds": sound_catalog()}


@router.get("/devices")
async def devices(db: AsyncSession = Depends(get_db)):
    return {"items": await list_devices(db)}


@router.post("/subscribe", status_code=201)
async def subscribe(
    payload: PushSubscribeIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not subscribe_limiter.allow(client_key(_request_host(request), "notifications:subscribe")):
        raise HTTPException(status_code=429, detail="Слишком много запросов")

    if not payload.endpoint.startswith("https://"):
        raise HTTPException(status_code=422, detail="Push endpoint должен быть HTTPS")

    try:
        device = await register_device(
            db,
            endpoint=payload.endpoint,
            p256dh=payload.keys.p256dh,
            auth=payload.keys.auth,
            device_name=payload.device_name,
            device_type=payload.device_type,
            user_agent=request.headers.get("user-agent", ""),
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    return {"device": device}


@router.delete("/devices/{device_id}")
async def remove_device(device_id: int, db: AsyncSession = Depends(get_db)):
    deleted = await delete_device(db, device_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Устройство не найдено")
    return {"ok": True}


@router.post("/devices/{device_id}/disable")
async def disable_device(device_id: int, db: AsyncSession = Depends(get_db)):
    device = await set_device_active(db, device_id, False)
    if device is None:
        raise HTTPException(status_code=404, detail="Устройство не найдено")
    return {"device": device}


@router.post("/devices/{device_id}/enable")
async def enable_device(device_id: int, db: AsyncSession = Depends(get_db)):
    device = await set_device_active(db, device_id, True)
    if device is None:
        raise HTTPException(status_code=404, detail="Устройство не найдено")
    return {"device": device}


@router.post("/test")
async def test_notification(request: Request, db: AsyncSession = Depends(get_db)):
    if not test_limiter.allow(client_key(_request_host(request), "notifications:test")):
        raise HTTPException(status_code=429, detail="Тестовые уведомления слишком частые")
    return await send_test_notification(db)


@router.post("/send")
async def send_notification(
    payload: SendNotificationIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not send_limiter.allow(client_key(_request_host(request), "notifications:send")):
        raise HTTPException(status_code=429, detail="Слишком много запросов")
    return await send_manual_notification(db, title=payload.title, message=payload.message)


@router.get("/logs")
async def notification_logs(
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    return {"items": await list_logs(db, limit=limit)}


@router.post("/events/order-created")
async def event_order_created(
    payload: OrderEventIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not send_limiter.allow(client_key(_request_host(request), "notifications:event")):
        raise HTTPException(status_code=429, detail="Слишком много запросов")

    from app.services.push_notifications import notify_order_event_from_db

    result = await notify_order_event_from_db(db, payload.order_id, "order_created")
    if result is None:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    return result


@router.post("/events/order-cancelled")
async def event_order_cancelled(
    payload: OrderEventIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not send_limiter.allow(client_key(_request_host(request), "notifications:event")):
        raise HTTPException(status_code=429, detail="Слишком много запросов")

    from app.services.push_notifications import notify_order_event_from_db

    result = await notify_order_event_from_db(db, payload.order_id, "order_cancelled")
    if result is None:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    return result


@router.post("/events/order-status")
async def event_order_status(
    payload: OrderStatusEventIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not send_limiter.allow(client_key(_request_host(request), "notifications:event")):
        raise HTTPException(status_code=429, detail="Слишком много запросов")

    from app.services.push_notifications import notify_order_event_from_db

    result = await notify_order_event_from_db(
        db, payload.order_id, "order_status", status=payload.status
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Заказ не найден")
    return result

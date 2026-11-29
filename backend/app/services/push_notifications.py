"""Order sound & Web Push notification service.

Design goals:
- Never block order creation: delivery is always called from a background task.
- Idempotent: every automatic event has a ``dedupe_key``.
- Retryable: failed deliveries are stored with their JSON payload and retried
  by a small PostgreSQL-backed worker.
- Honest about platform limits: a service worker can always show a system
  notification, but custom audio only plays when an admin page/app is alive.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.database import AsyncSessionLocal
from app.models import NotificationLog, NotificationSettings, Order, PushDevice
from app.models.notifications import DEFAULT_ADMIN_ID

logger = logging.getLogger(__name__)

MAX_TITLE = 180
MAX_MESSAGE = 900


SOUND_CATALOG: list[dict[str, Any]] = [
    {
        "id": "classic_bell",
        "number": 1,
        "name": "Classic Bell",
        "file": "01-classic-bell.mp3",
        "description": "Тёплый двойной звонок для новых заказов.",
    },
    {
        "id": "cash_register",
        "number": 2,
        "name": "Cash Register",
        "file": "02-cash-register.mp3",
        "description": "Кассовый «динь» и звук открытия ящика.",
    },
    {
        "id": "digital_alert",
        "number": 3,
        "name": "Digital Alert",
        "file": "03-digital-alert.mp3",
        "description": "Короткие цифровые сигналы, хорошо слышны в шуме.",
    },
    {
        "id": "soft_piano",
        "number": 4,
        "name": "Soft Piano",
        "file": "04-soft-piano.mp3",
        "description": "Мягкое фортепианное арпеджио.",
    },
    {
        "id": "corporate_notification",
        "number": 5,
        "name": "Corporate Notification",
        "file": "05-corporate-notification.mp3",
        "description": "Сдержанный деловой сигнал.",
    },
    {
        "id": "modern_pop",
        "number": 6,
        "name": "Modern Pop",
        "file": "06-modern-pop.mp3",
        "description": "Современный синтезаторный мотив.",
    },
    {
        "id": "uzbek_melody",
        "number": 7,
        "name": "Uzbek Melody",
        "file": "07-uzbek-melody.mp3",
        "description": "Восточный наигрыш в характере макома.",
    },
    {
        "id": "notification_pro",
        "number": 8,
        "name": "Notification Pro",
        "file": "08-notification-pro.mp3",
        "description": "Чёткие восходящие сигналы.",
    },
    {
        "id": "marimba",
        "number": 9,
        "name": "Marimba",
        "file": "09-marimba.mp3",
        "description": "Деревянные маримба-ноты.",
    },
    {
        "id": "grand_chime",
        "number": 10,
        "name": "Grand Chime",
        "file": "10-grand-chime.mp3",
        "description": "Торжественные колокольчики с длинным хвостом.",
    },
]

SOUND_BY_ID = {sound["id"]: sound for sound in SOUND_CATALOG}
DEFAULT_SOUND_ID = SOUND_CATALOG[0]["id"]

STATUS_LABELS_RU = {
    "new": "Новый",
    "confirmed": "Подтверждён",
    "delivering": "В доставке",
    "done": "Выполнен",
    "cancelled": "Отменён",
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def format_money(value: int | float | None) -> str:
    amount = int(value or 0)
    return f"{amount:,}".replace(",", " ") + " сум"


def sound_catalog() -> list[dict[str, Any]]:
    return [
        {
            **sound,
            "url": f"/static/sounds/{sound['file']}",
        }
        for sound in SOUND_CATALOG
    ]


def normalize_sound_id(value: str | None) -> str:
    return value if value in SOUND_BY_ID else DEFAULT_SOUND_ID


def detect_device_type(user_agent: str | None) -> str:
    ua = (user_agent or "").lower()
    if "android" in ua:
        return "android"
    if any(token in ua for token in ("iphone", "ipad", "ipod")):
        return "ios"
    if "windows" in ua:
        return "windows"
    if any(token in ua for token in ("macintosh", "mac os", "macos")):
        return "mac"
    if "linux" in ua:
        return "linux"
    return "other"


def default_device_name(device_type: str) -> str:
    return {
        "android": "Android телефон",
        "ios": "iPhone / iPad",
        "windows": "Windows ноутбук",
        "mac": "Mac",
        "linux": "Linux",
        "other": "Устройство",
    }.get(device_type, "Устройство")


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _public_key_from_vapid(vapid) -> str:
    from cryptography.hazmat.primitives import serialization

    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962,
        serialization.PublicFormat.UncompressedPoint,
    )
    return _b64url(raw)


def _load_vapid_private(value: str):
    from py_vapid import Vapid

    value = (value or "").strip()
    if not value:
        return None
    if "BEGIN" in value:
        return Vapid.from_pem(value.encode("utf-8"))
    return Vapid.from_string(private_key=value)


def _generate_vapid_pair() -> tuple[str, str]:
    from py_vapid import Vapid

    vapid = Vapid()
    vapid.generate_keys()
    private_pem = vapid.private_pem().decode("utf-8")
    return _public_key_from_vapid(vapid), private_pem


async def get_or_create_settings(db: AsyncSession) -> NotificationSettings:
    row = await db.scalar(
        select(NotificationSettings).where(
            NotificationSettings.admin_id == DEFAULT_ADMIN_ID
        )
    )
    if row is not None:
        return row

    row = NotificationSettings(
        admin_id=DEFAULT_ADMIN_ID,
        selected_sound=DEFAULT_SOUND_ID,
        repeat_signal=settings.NOTIFICATION_REPEAT_SIGNAL,
        repeat_interval_seconds=settings.NOTIFICATION_REPEAT_INTERVAL_SECONDS,
    )
    db.add(row)
    try:
        await db.commit()
        await db.refresh(row)
        return row
    except IntegrityError:
        await db.rollback()
        row = await db.scalar(
            select(NotificationSettings).where(
                NotificationSettings.admin_id == DEFAULT_ADMIN_ID
            )
        )
        if row is None:
            raise
        return row


def _env_vapid_pair() -> tuple[str, str] | None:
    public = (settings.VAPID_PUBLIC_KEY or "").strip()
    private = (settings.VAPID_PRIVATE_KEY or "").strip()
    if public and private:
        return public, private
    return None


async def ensure_vapid_keys(db: AsyncSession, row: NotificationSettings) -> tuple[str, str, str]:
    """Return ``(public_key, private_key, source)``.

    Environment variables win. Otherwise a pair is generated once and stored in
    PostgreSQL so it survives Render restarts and redeploys.
    """
    env_pair = _env_vapid_pair()
    if env_pair is not None:
        return env_pair[0], env_pair[1], "env"

    if row.vapid_public_key and row.vapid_private_key:
        return row.vapid_public_key, row.vapid_private_key, "database"

    public_key, private_key = _generate_vapid_pair()
    row.vapid_public_key = public_key
    row.vapid_private_key = private_key
    await db.commit()
    await db.refresh(row)
    logger.info("Generated a new VAPID key pair and stored it in PostgreSQL")
    return public_key, private_key, "generated"


async def resolve_vapid(db: AsyncSession) -> tuple[str, Any]:
    row = await get_or_create_settings(db)
    public_key, private_key, _source = await ensure_vapid_keys(db, row)
    vapid = _load_vapid_private(private_key)
    return public_key, vapid


def serialize_settings(row: NotificationSettings, public_key: str, source: str) -> dict[str, Any]:
    return {
        "admin_id": row.admin_id,
        "enabled": bool(row.enabled),
        "sound_enabled": bool(row.sound_enabled),
        "selected_sound": normalize_sound_id(row.selected_sound),
        "volume": int(row.volume or 0),
        "notify_new_orders": bool(row.notify_new_orders),
        "notify_cancelled_orders": bool(row.notify_cancelled_orders),
        "notify_status_changes": bool(row.notify_status_changes),
        "repeat_signal": int(row.repeat_signal or 1),
        "repeat_interval_seconds": int(row.repeat_interval_seconds or 15),
        "vapid_public_key": public_key,
        "vapid_source": source,
        "vapid_configured": bool(public_key),
        "sounds": sound_catalog(),
        "limits": {
            "max_title": MAX_TITLE,
            "max_message": MAX_MESSAGE,
            "max_attempts": settings.NOTIFICATION_MAX_ATTEMPTS,
        },
        "updated_at": _iso(row.updated_at),
    }


def apply_settings_payload(row: NotificationSettings, payload: dict[str, Any]) -> None:
    if "enabled" in payload:
        row.enabled = bool(payload["enabled"])
    if "sound_enabled" in payload:
        row.sound_enabled = bool(payload["sound_enabled"])
    if "selected_sound" in payload:
        row.selected_sound = normalize_sound_id(payload.get("selected_sound"))
    if "volume" in payload:
        row.volume = max(0, min(100, int(payload.get("volume") or 0)))
    if "notify_new_orders" in payload:
        row.notify_new_orders = bool(payload["notify_new_orders"])
    if "notify_cancelled_orders" in payload:
        row.notify_cancelled_orders = bool(payload["notify_cancelled_orders"])
    if "notify_status_changes" in payload:
        row.notify_status_changes = bool(payload["notify_status_changes"])
    if "repeat_signal" in payload:
        row.repeat_signal = max(1, min(5, int(payload.get("repeat_signal") or 1)))
    if "repeat_interval_seconds" in payload:
        row.repeat_interval_seconds = max(
            5, min(120, int(payload.get("repeat_interval_seconds") or 15))
        )


def serialize_device(device: PushDevice) -> dict[str, Any]:
    endpoint = device.endpoint or ""
    return {
        "id": device.id,
        "device_name": device.device_name or default_device_name(device.device_type),
        "device_type": device.device_type,
        "is_active": bool(device.is_active),
        "endpoint_hint": endpoint[-14:] if endpoint else "",
        "created_at": _iso(device.created_at),
        "last_used_at": _iso(device.last_used_at),
        "failed_count": int(device.failed_count or 0),
        "last_error": device.last_error or "",
    }


def serialize_log(log: NotificationLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "order_id": log.order_id,
        "notification_type": log.notification_type,
        "title": log.title,
        "message": log.message,
        "delivery_status": log.delivery_status,
        "sent_count": int(log.sent_count or 0),
        "failed_count": int(log.failed_count or 0),
        "attempts": int(log.attempts or 0),
        "last_error": log.last_error or "",
        "created_at": _iso(log.created_at),
        "next_retry_at": _iso(log.next_retry_at),
    }


async def list_devices(db: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(PushDevice)
            .where(PushDevice.admin_id == DEFAULT_ADMIN_ID)
            .order_by(PushDevice.created_at.desc(), PushDevice.id.desc())
        )
    ).scalars().all()
    return [serialize_device(row) for row in rows]


async def register_device(
    db: AsyncSession,
    *,
    endpoint: str,
    p256dh: str,
    auth: str,
    device_name: str,
    device_type: str,
    user_agent: str,
) -> dict[str, Any]:
    endpoint = (endpoint or "").strip()
    if not endpoint.startswith("https://"):
        raise ValueError("Push endpoint must be an HTTPS URL")
    if not p256dh or not auth:
        raise ValueError("Push subscription keys are required")

    device_type = (device_type or detect_device_type(user_agent)).strip().lower()
    if device_type not in {"android", "ios", "windows", "mac", "linux", "other"}:
        device_type = detect_device_type(user_agent)

    name = (device_name or "").strip()[:120] or default_device_name(device_type)

    existing = await db.scalar(
        select(PushDevice).where(PushDevice.endpoint == endpoint)
    )
    if existing is not None:
        existing.p256dh = p256dh
        existing.auth = auth
        existing.device_name = name
        existing.device_type = device_type
        existing.user_agent = (user_agent or "")[:400]
        existing.is_active = True
        existing.failed_count = 0
        existing.last_error = ""
        device = existing
    else:
        device = PushDevice(
            admin_id=DEFAULT_ADMIN_ID,
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            device_name=name,
            device_type=device_type,
            user_agent=(user_agent or "")[:400],
            is_active=True,
        )
        db.add(device)

    await db.commit()
    await db.refresh(device)
    return serialize_device(device)


async def get_device(db: AsyncSession, device_id: int) -> PushDevice | None:
    return await db.scalar(
        select(PushDevice).where(
            PushDevice.id == device_id,
            PushDevice.admin_id == DEFAULT_ADMIN_ID,
        )
    )


async def set_device_active(db: AsyncSession, device_id: int, active: bool) -> dict[str, Any] | None:
    device = await get_device(db, device_id)
    if device is None:
        return None
    device.is_active = active
    if active:
        device.failed_count = 0
        device.last_error = ""
    await db.commit()
    await db.refresh(device)
    return serialize_device(device)


async def delete_device(db: AsyncSession, device_id: int) -> bool:
    device = await get_device(db, device_id)
    if device is None:
        return False
    await db.delete(device)
    await db.commit()
    return True


def _preference_enabled(row: NotificationSettings, notification_type: str) -> bool:
    if not row.enabled:
        return False
    if notification_type == "order_created":
        return bool(row.notify_new_orders)
    if notification_type == "order_cancelled":
        return bool(row.notify_cancelled_orders)
    if notification_type == "order_status":
        return bool(row.notify_status_changes)
    return True


def _build_payload(
    row: NotificationSettings,
    *,
    notification_type: str,
    title: str,
    message: str,
    order_id: int | None,
    tag: str,
) -> dict[str, Any]:
    return {
        "type": notification_type,
        "title": title[:MAX_TITLE],
        "body": message[:MAX_MESSAGE],
        "order_id": order_id,
        "tag": tag,
        "sound": normalize_sound_id(row.selected_sound),
        "volume": max(0, min(100, int(row.volume or 0))),
        "repeat": max(1, min(5, int(row.repeat_signal or 1))),
        "repeat_interval": max(5, min(120, int(row.repeat_interval_seconds or 15))),
        "sound_enabled": bool(row.sound_enabled),
        "url": "/",
        "timestamp": _iso(utcnow()),
    }


def _push_subscription(device: PushDevice) -> dict[str, Any]:
    return {
        "endpoint": device.endpoint,
        "keys": {"p256dh": device.p256dh, "auth": device.auth},
    }


async def _deliver_to_device(device: PushDevice, payload: dict[str, Any], vapid) -> tuple[bool, bool, str]:
    """Return ``(ok, gone, error)``."""
    from pywebpush import WebPushException, webpush

    try:
        await asyncio.to_thread(
            webpush,
            subscription_info=_push_subscription(device),
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=vapid,
            vapid_claims={"sub": settings.VAPID_SUBJECT or "mailto:admin@example.com"},
            ttl=3600,
            timeout=15,
        )
        return True, False, ""
    except WebPushException as error:
        status = getattr(getattr(error, "response", None), "status_code", None)
        gone = status in (404, 410)
        return False, gone, str(error)[:500]
    except Exception as error:  # network / serialization / key errors
        return False, False, str(error)[:500]


async def _send_to_devices(
    db: AsyncSession,
    row: NotificationSettings,
    payload: dict[str, Any],
) -> tuple[int, int, list[str]]:
    public_key, private_key, _source = await ensure_vapid_keys(db, row)

    devices = (
        await db.execute(
            select(PushDevice).where(
                PushDevice.admin_id == DEFAULT_ADMIN_ID,
                PushDevice.is_active.is_(True),
            )
        )
    ).scalars().all()

    vapid = _load_vapid_private(private_key)
    if vapid is None:
        error = "VAPID private key is not configured"
        return 0, len(devices), ([error] if devices else [])

    sent = 0
    failed = 0
    errors: list[str] = []
    now = utcnow()

    for device in devices:
        ok, gone, error = await _deliver_to_device(device, payload, vapid)
        if ok:
            sent += 1
            device.last_used_at = now
            device.failed_count = 0
            device.last_error = ""
        else:
            failed += 1
            device.failed_count = int(device.failed_count or 0) + 1
            device.last_error = error
            errors.append(error)
            if gone:
                device.is_active = False

    return sent, failed, errors


async def _find_log(db: AsyncSession, dedupe_key: str | None) -> NotificationLog | None:
    if not dedupe_key:
        return None
    return await db.scalar(
        select(NotificationLog).where(NotificationLog.dedupe_key == dedupe_key)
    )


async def deliver_notification(
    db: AsyncSession,
    *,
    notification_type: str,
    title: str,
    message: str,
    order_id: int | None = None,
    dedupe_key: str | None = None,
    respect_preferences: bool = True,
) -> dict[str, Any]:
    row = await get_or_create_settings(db)

    existing = await _find_log(db, dedupe_key)
    if existing is not None and existing.delivery_status in {
        "sent",
        "partial",
        "pending",
        "skipped",
        "no_devices",
    }:
        return {**serialize_log(existing), "duplicate": True}

    if respect_preferences and not _preference_enabled(row, notification_type):
        log = existing or NotificationLog(
            admin_id=DEFAULT_ADMIN_ID,
            order_id=order_id,
            notification_type=notification_type,
            dedupe_key=dedupe_key,
        )
        log.title = title[:MAX_TITLE]
        log.message = message[:MAX_MESSAGE]
        log.delivery_status = "skipped"
        log.last_error = "Уведомление отключено в настройках"
        log.payload = ""
        log.next_retry_at = None
        db.add(log)
        await db.commit()
        await db.refresh(log)
        return serialize_log(log)

    payload = _build_payload(
        row,
        notification_type=notification_type,
        title=title,
        message=message,
        order_id=order_id,
        tag=dedupe_key or f"uy-{notification_type}-{order_id or int(utcnow().timestamp())}",
    )

    log = existing or NotificationLog(
        admin_id=DEFAULT_ADMIN_ID,
        order_id=order_id,
        notification_type=notification_type,
        dedupe_key=dedupe_key,
    )
    log.title = payload["title"]
    log.message = payload["body"]
    log.payload = json.dumps(payload, ensure_ascii=False)
    log.attempts = int(log.attempts or 0) + 1
    db.add(log)
    try:
        await db.flush()
    except IntegrityError:
        # Concurrent duplicate: use the row that won the unique constraint.
        await db.rollback()
        found = await _find_log(db, dedupe_key)
        if found is not None:
            return {**serialize_log(found), "duplicate": True}
        raise

    sent, failed, errors = await _send_to_devices(db, row, payload)

    if sent and not failed:
        log.delivery_status = "sent"
    elif sent and failed:
        log.delivery_status = "partial"
    elif failed:
        log.delivery_status = "failed"
    else:
        log.delivery_status = "no_devices"

    log.sent_count = sent
    log.failed_count = failed
    log.last_error = "; ".join(errors)[:1000] if errors else ""
    if log.delivery_status in {"failed", "partial", "no_devices"}:
        if log.delivery_status != "no_devices" and log.attempts < settings.NOTIFICATION_MAX_ATTEMPTS:
            log.next_retry_at = utcnow() + timedelta(
                seconds=settings.NOTIFICATION_RETRY_SECONDS
            )
        else:
            log.next_retry_at = None
    else:
        log.next_retry_at = None

    await db.commit()
    await db.refresh(log)
    logger.info(
        "Notification %s for order=%s: %s (sent=%s failed=%s)",
        notification_type,
        order_id,
        log.delivery_status,
        sent,
        failed,
    )
    return serialize_log(log)


async def send_test_notification(db: AsyncSession) -> dict[str, Any]:
    row = await get_or_create_settings(db)
    sound = SOUND_BY_ID.get(normalize_sound_id(row.selected_sound), SOUND_BY_ID[DEFAULT_SOUND_ID])
    return await deliver_notification(
        db,
        notification_type="test",
        title="Uy Textile · Тестовое уведомление",
        message=f"Уведомления работают. Мелодия: {sound['name']}.",
        dedupe_key=None,
        respect_preferences=False,
    )


async def send_manual_notification(
    db: AsyncSession, *, title: str, message: str
) -> dict[str, Any]:
    return await deliver_notification(
        db,
        notification_type="manual",
        title=title or "Uy Textile",
        message=message or "Сообщение администратора",
        dedupe_key=None,
        respect_preferences=False,
    )


async def _load_order(db: AsyncSession, order_id: int) -> Order | None:
    return await db.scalar(
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.id == order_id)
    )


def _order_summary(order: Order) -> str:
    return f"Сумма: {format_money(order.total)} · Позиций: {len(order.items or [])}"


async def notify_order_created(order_id: int) -> None:
    """Background task: safe to call after the order transaction committed."""
    try:
        async with AsyncSessionLocal() as db:
            order = await _load_order(db, order_id)
            if order is None:
                logger.warning("order_created notification: order %s not found", order_id)
                return
            await deliver_notification(
                db,
                notification_type="order_created",
                title=f"Новый заказ {order.number}",
                message=_order_summary(order),
                order_id=order.id,
                dedupe_key=f"order_created:{order.id}",
            )
    except Exception:
        logger.exception("order_created notification failed for order %s", order_id)


async def notify_order_cancelled(order_id: int) -> None:
    try:
        async with AsyncSessionLocal() as db:
            order = await _load_order(db, order_id)
            if order is None:
                return
            await deliver_notification(
                db,
                notification_type="order_cancelled",
                title=f"Заказ отменён {order.number}",
                message=_order_summary(order),
                order_id=order.id,
                dedupe_key=f"order_cancelled:{order.id}",
            )
    except Exception:
        logger.exception("order_cancelled notification failed for order %s", order_id)


async def notify_order_status_changed(order_id: int, status: str) -> None:
    try:
        async with AsyncSessionLocal() as db:
            order = await _load_order(db, order_id)
            if order is None:
                return
            label = STATUS_LABELS_RU.get(status, status)
            await deliver_notification(
                db,
                notification_type="order_status",
                title=f"Статус заказа {order.number}",
                message=f"Новый статус: {label}. {_order_summary(order)}",
                order_id=order.id,
                dedupe_key=f"order_status:{order.id}:{status}",
            )
    except Exception:
        logger.exception("order_status notification failed for order %s", order_id)


async def notify_order_event_from_db(db: AsyncSession, order_id: int, event_type: str, status: str | None = None) -> dict[str, Any] | None:
    order = await _load_order(db, order_id)
    if order is None:
        return None
    if event_type == "order_created":
        return await deliver_notification(
            db,
            notification_type="order_created",
            title=f"Новый заказ {order.number}",
            message=_order_summary(order),
            order_id=order.id,
            dedupe_key=f"order_created:{order.id}",
        )
    if event_type == "order_cancelled":
        return await deliver_notification(
            db,
            notification_type="order_cancelled",
            title=f"Заказ отменён {order.number}",
            message=_order_summary(order),
            order_id=order.id,
            dedupe_key=f"order_cancelled:{order.id}",
        )
    if event_type == "order_status":
        label = STATUS_LABELS_RU.get(status or order.status, status or order.status)
        return await deliver_notification(
            db,
            notification_type="order_status",
            title=f"Статус заказа {order.number}",
            message=f"Новый статус: {label}. {_order_summary(order)}",
            order_id=order.id,
            dedupe_key=f"order_status:{order.id}:{status or order.status}",
        )
    raise ValueError(f"Unknown order event: {event_type}")


async def list_logs(db: AsyncSession, limit: int = 50) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(NotificationLog)
            .order_by(NotificationLog.created_at.desc(), NotificationLog.id.desc())
            .limit(max(1, min(200, limit)))
        )
    ).scalars().all()
    return [serialize_log(row) for row in rows]


async def retry_due_notifications() -> int:
    """Retry temporary failures. Returns the number of processed logs."""
    now = utcnow()
    processed = 0
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(NotificationLog)
                .where(
                    NotificationLog.delivery_status.in_(["failed", "partial", "pending"]),
                    NotificationLog.attempts < settings.NOTIFICATION_MAX_ATTEMPTS,
                    (NotificationLog.next_retry_at.is_(None))
                    | (NotificationLog.next_retry_at <= now),
                )
                .order_by(NotificationLog.id.asc())
                .limit(20)
            )
        ).scalars().all()

        for log in rows:
            if not log.payload:
                # A crash between creating the log and storing the payload can
                # leave a row that can never be retried. Mark it failed instead
                # of keeping it pending forever.
                log.delivery_status = "failed"
                log.last_error = "Notification payload is empty"
                log.next_retry_at = None
                continue
            try:
                payload = json.loads(log.payload)
            except Exception:
                log.delivery_status = "failed"
                log.last_error = "Broken notification payload"
                log.next_retry_at = None
                continue

            row = await get_or_create_settings(db)
            sent, failed, errors = await _send_to_devices(db, row, payload)
            log.attempts = int(log.attempts or 0) + 1
            log.sent_count = sent
            log.failed_count = failed
            log.last_error = "; ".join(errors)[:1000] if errors else ""
            if sent and not failed:
                log.delivery_status = "sent"
                log.next_retry_at = None
            elif sent and failed:
                log.delivery_status = "partial"
                log.next_retry_at = (
                    utcnow() + timedelta(seconds=settings.NOTIFICATION_RETRY_SECONDS)
                    if log.attempts < settings.NOTIFICATION_MAX_ATTEMPTS
                    else None
                )
            elif failed:
                log.delivery_status = "failed"
                log.next_retry_at = (
                    utcnow() + timedelta(seconds=settings.NOTIFICATION_RETRY_SECONDS)
                    if log.attempts < settings.NOTIFICATION_MAX_ATTEMPTS
                    else None
                )
            else:
                log.delivery_status = "no_devices"
                log.next_retry_at = None
            processed += 1

        await db.commit()
    return processed


async def notification_retry_loop(stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            await retry_due_notifications()
        except Exception:
            logger.exception("notification retry worker error")
        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=max(15, int(settings.NOTIFICATION_RETRY_SECONDS)),
            )
        except asyncio.TimeoutError:
            pass

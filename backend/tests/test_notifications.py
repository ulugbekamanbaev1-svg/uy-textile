from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import models  # noqa: F401  (register all tables on Base.metadata)
from app.database import Base
from app.models import NotificationLog, NotificationSettings, PushDevice
from app.services import push_notifications as service

pytest.importorskip("aiosqlite")

STATIC_SOUNDS = Path(__file__).resolve().parents[1] / "app" / "static" / "sounds"


@pytest_asyncio.fixture
async def db_session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'notifications.db'}")
    tables = [
        NotificationSettings.__table__,
        PushDevice.__table__,
        NotificationLog.__table__,
    ]
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_connection: Base.metadata.create_all(
                sync_connection, tables=tables
            )
        )

    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        yield session

    await engine.dispose()


def test_sound_catalog_has_ten_distinct_local_files():
    sounds = service.sound_catalog()
    assert len(sounds) == 10
    assert [sound["number"] for sound in sounds] == list(range(1, 11))
    assert len({sound["id"] for sound in sounds}) == 10
    assert len({sound["file"] for sound in sounds}) == 10

    for sound in sounds:
        path = STATIC_SOUNDS / sound["file"]
        assert path.exists(), f"missing sound file: {path}"
        assert path.suffix == ".mp3"
        assert path.stat().st_size > 10_000
        assert sound["url"] == f"/static/sounds/{sound['file']}"


def test_device_type_detection():
    assert service.detect_device_type("Mozilla/5.0 (Linux; Android 14; Pixel 8)") == "android"
    assert service.detect_device_type("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)") == "ios"
    assert service.detect_device_type("Mozilla/5.0 (Windows NT 10.0; Win64; x64)") == "windows"
    assert service.detect_device_type("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)") == "mac"
    assert service.detect_device_type("Mozilla/5.0 (X11; Linux x86_64)") == "linux"
    assert service.detect_device_type("") == "other"


def test_vapid_pair_generation_roundtrip():
    public_key, private_key = service._generate_vapid_pair()
    assert public_key
    assert private_key.startswith("-----BEGIN")

    loaded = service._load_vapid_private(private_key)
    assert loaded is not None
    assert service._public_key_from_vapid(loaded) == public_key

    raw = service._b64url(loaded.private_key.private_numbers().private_value.to_bytes(32, "big"))
    assert service._load_vapid_private(raw) is not None


@pytest.mark.asyncio
async def test_settings_defaults_and_clamping(db_session: AsyncSession):
    row = await service.get_or_create_settings(db_session)
    assert row.admin_id == 0
    assert row.selected_sound == "classic_bell"
    assert row.volume == 80

    service.apply_settings_payload(
        row,
        {
            "volume": 999,
            "selected_sound": "does-not-exist",
            "repeat_signal": 99,
            "repeat_interval_seconds": 1,
            "enabled": False,
        },
    )
    await db_session.commit()
    await db_session.refresh(row)

    assert row.volume == 100
    assert row.selected_sound == "classic_bell"
    assert row.repeat_signal == 5
    assert row.repeat_interval_seconds == 5
    assert row.enabled is False

    # A second call must reuse the same row (one store, one profile).
    again = await service.get_or_create_settings(db_session)
    assert again.id == row.id


@pytest.mark.asyncio
async def test_device_registration_upserts_by_endpoint(db_session: AsyncSession):
    endpoint = "https://push.example.com/subscription/abc"

    first = await service.register_device(
        db_session,
        endpoint=endpoint,
        p256dh="p256dh-key",
        auth="auth-key",
        device_name="Android телефон",
        device_type="android",
        user_agent="Android",
    )
    second = await service.register_device(
        db_session,
        endpoint=endpoint,
        p256dh="p256dh-key-2",
        auth="auth-key-2",
        device_name="Мой телефон",
        device_type="android",
        user_agent="Android 14",
    )

    assert first["id"] == second["id"]
    assert second["device_name"] == "Мой телефон"

    count = await db_session.scalar(select(func.count()).select_from(PushDevice))
    assert count == 1

    listed = await service.list_devices(db_session)
    assert len(listed) == 1
    assert listed[0]["endpoint_hint"] == endpoint[-14:]

    assert await service.delete_device(db_session, first["id"]) is True
    assert await service.list_devices(db_session) == []


@pytest.mark.asyncio
async def test_device_rejects_insecure_endpoint(db_session: AsyncSession):
    with pytest.raises(ValueError):
        await service.register_device(
            db_session,
            endpoint="http://insecure.example.com/push",
            p256dh="key",
            auth="auth",
            device_name="Bad",
            device_type="other",
            user_agent="",
        )


@pytest.mark.asyncio
async def test_delivery_without_devices_is_logged(db_session: AsyncSession):
    result = await service.deliver_notification(
        db_session,
        notification_type="order_created",
        title="Новый заказ UY-00001",
        message="Сумма: 100 000 сум",
        order_id=1,
        dedupe_key="order_created:1",
    )
    assert result["delivery_status"] == "no_devices"
    assert result["sent_count"] == 0

    count = await db_session.scalar(select(func.count()).select_from(NotificationLog))
    assert count == 1


@pytest.mark.asyncio
async def test_delivery_is_idempotent_and_sends_to_devices(
    db_session: AsyncSession, monkeypatch
):
    await service.register_device(
        db_session,
        endpoint="https://push.example.com/subscription/device-1",
        p256dh="p256dh-key",
        auth="auth-key",
        device_name="Windows ноутбук",
        device_type="windows",
        user_agent="Windows",
    )

    calls = {"count": 0}

    async def fake_deliver(device, payload, vapid):
        calls["count"] += 1
        assert payload["title"] == "Новый заказ UY-00002"
        assert payload["sound"] == "classic_bell"
        return True, False, ""

    monkeypatch.setattr(service, "_deliver_to_device", fake_deliver)

    first = await service.deliver_notification(
        db_session,
        notification_type="order_created",
        title="Новый заказ UY-00002",
        message="Сумма: 250 000 сум",
        order_id=2,
        dedupe_key="order_created:2",
    )
    second = await service.deliver_notification(
        db_session,
        notification_type="order_created",
        title="Новый заказ UY-00002",
        message="Сумма: 250 000 сум",
        order_id=2,
        dedupe_key="order_created:2",
    )

    assert first["delivery_status"] == "sent"
    assert first["sent_count"] == 1
    assert second.get("duplicate") is True
    assert calls["count"] == 1

    logs = await db_session.scalar(select(func.count()).select_from(NotificationLog))
    assert logs == 1


@pytest.mark.asyncio
async def test_disabled_preferences_create_skipped_log(db_session: AsyncSession):
    row = await service.get_or_create_settings(db_session)
    row.notify_new_orders = False
    await db_session.commit()

    result = await service.deliver_notification(
        db_session,
        notification_type="order_created",
        title="Новый заказ UY-00003",
        message="Сумма: 1 сум",
        order_id=3,
        dedupe_key="order_created:3",
    )
    assert result["delivery_status"] == "skipped"

    row.notify_new_orders = True
    await db_session.commit()


@pytest.mark.asyncio
async def test_test_notification_ignores_master_switch(db_session: AsyncSession, monkeypatch):
    row = await service.get_or_create_settings(db_session)
    row.enabled = False
    await db_session.commit()

    async def fake_deliver(device, payload, vapid):
        return True, False, ""

    monkeypatch.setattr(service, "_deliver_to_device", fake_deliver)
    await service.register_device(
        db_session,
        endpoint="https://push.example.com/subscription/device-2",
        p256dh="p256dh-key",
        auth="auth-key",
        device_name="Телефон",
        device_type="android",
        user_agent="Android",
    )

    result = await service.send_test_notification(db_session)
    assert result["delivery_status"] == "sent"
    assert result["sent_count"] == 1

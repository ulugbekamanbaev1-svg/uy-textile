from __future__ import annotations

import base64

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import push_notifications as service
from app.services import telegram_auth


def _basic(password: str) -> str:
    return "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()


def test_password_matches(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "s3cret")
    assert telegram_auth.password_matches(_basic("s3cret")) is True
    assert telegram_auth.password_matches(_basic("wrong")) is False
    assert telegram_auth.password_matches(None) is False


@pytest.mark.asyncio
async def test_require_admin_rejects_missing_credentials_in_production(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "s3cret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "production")

    with pytest.raises(HTTPException) as error:
        await telegram_auth.require_admin(x_telegram_init_data=None, authorization=None)
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_require_admin_accepts_basic_password(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "s3cret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "production")

    assert await telegram_auth.require_admin(
        x_telegram_init_data=None, authorization=_basic("s3cret")
    ) == 0


def test_notification_endpoints_require_admin(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "s3cret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "production")

    client = TestClient(app)

    for method, path in [
        ("get", "/api/notifications/settings"),
        ("get", "/api/notifications/devices"),
        ("post", "/api/notifications/test"),
        ("post", "/api/notifications/send"),
        ("delete", "/api/notifications/devices/1"),
        ("post", "/api/notifications/events/order-created"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 401, (method, path, response.status_code)


def test_notification_endpoints_reject_wrong_password(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "s3cret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "production")

    client = TestClient(app)
    response = client.get(
        "/api/notifications/settings",
        headers={"Authorization": _basic("wrong")},
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_order_notification_never_raises_when_database_is_down(monkeypatch):
    def broken_session_factory():
        raise RuntimeError("database is down")

    monkeypatch.setattr(service, "AsyncSessionLocal", broken_session_factory)

    # Must be swallowed: a Push failure can never break checkout.
    await service.notify_order_created(12345)
    await service.notify_order_cancelled(12345)
    await service.notify_order_status_changed(12345, "confirmed")


def test_notification_payload_contains_no_customer_pii():
    # The automatic order message is built from order number/total only.
    class Item:
        pass

    class Order:
        number = "@client-00042"
        total = 1_250_000

        def __init__(self):
            self.items = [Item(), Item(), Item()]

    summary = service._order_summary(Order())
    assert "1 250 000 сум" in summary
    assert "Позиций: 3" in summary
    assert "phone" not in summary.lower()
    assert "address" not in summary.lower()

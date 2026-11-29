from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services import rate_limit, telegram_auth


def _basic(password: str) -> str:
    return "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()


def _make_init_data(bot_token: str, user_id: int = 12345, auth_date: int | None = None) -> str:
    if auth_date is None:
        auth_date = int(time.time())
    user = json.dumps({"id": user_id, "first_name": "Test"}, separators=(",", ":"))
    payload = {
        "auth_date": str(auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": user,
    }
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(payload.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret, data_check_string.encode(), hashlib.sha256).hexdigest()
    from urllib.parse import urlencode

    return urlencode(payload)


@pytest.fixture(autouse=True)
def _reset_limiters():
    # Keep tests deterministic: rate limiters are process-global.
    for obj in vars(rate_limit).values():
        if isinstance(obj, rate_limit.SlidingWindowLimiter):
            with obj._lock:
                obj._hits.clear()
    with telegram_auth._seen_initdata_lock:
        telegram_auth._seen_initdata_hashes.clear()
    yield
    for obj in vars(rate_limit).values():
        if isinstance(obj, rate_limit.SlidingWindowLimiter):
            with obj._lock:
                obj._hits.clear()
    with telegram_auth._seen_initdata_lock:
        telegram_auth._seen_initdata_hashes.clear()


@pytest.mark.asyncio
async def test_admin_default_password_rejected_in_production(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "admin123")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    assert telegram_auth.password_matches(_basic("admin123")) is False
    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=None, authorization=_basic("admin123"))
    assert err.value.status_code == 401


@pytest.mark.asyncio
async def test_admin_dev_bypass_disabled_in_production(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", True)

    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=None, authorization=None)
    assert err.value.status_code == 401


def test_telegram_init_data_rejects_bad_signature(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "123456:TEST_TOKEN")
    init_data = _make_init_data("123456:TEST_TOKEN")
    # Tamper with user
    tampered = init_data.replace("Test", "Hacker")
    with pytest.raises(HTTPException) as err:
        telegram_auth.verify_telegram_init_data(tampered)
    assert err.value.status_code == 401


def test_telegram_init_data_rejects_expired(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "123456:TEST_TOKEN")
    old = int(time.time()) - 86401
    init_data = _make_init_data("123456:TEST_TOKEN", auth_date=old)
    with pytest.raises(HTTPException) as err:
        telegram_auth.verify_telegram_init_data(init_data)
    assert err.value.status_code == 401


def test_telegram_init_data_rejects_future_auth_date(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "123456:TEST_TOKEN")
    future = int(time.time()) + 3600
    init_data = _make_init_data("123456:TEST_TOKEN", auth_date=future)
    with pytest.raises(HTTPException) as err:
        telegram_auth.verify_telegram_init_data(init_data)
    assert err.value.status_code == 401


def test_telegram_init_data_accepts_valid(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "123456:TEST_TOKEN")
    init_data = _make_init_data("123456:TEST_TOKEN", user_id=777)
    user = telegram_auth.verify_telegram_init_data(init_data)
    assert int(user["id"]) == 777


@pytest.mark.asyncio
async def test_admin_auth_rate_limited_after_failures(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    # Exhaust limiter (limit=20 by default)
    for _ in range(20):
        with pytest.raises(HTTPException) as err:
            await telegram_auth.require_admin(x_telegram_init_data=None, authorization=_basic("wrong"))
        assert err.value.status_code == 401

    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=None, authorization=_basic("wrong"))
    assert err.value.status_code == 429


def test_protected_admin_endpoints_require_auth(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    client = TestClient(app)
    paths = [
        ("get", "/api/admin/summary"),
        ("get", "/api/admin/products"),
        ("get", "/api/admin/orders"),
        ("get", "/api/notifications/settings"),
        ("get", "/api/notifications/devices"),
    ]
    for method, path in paths:
        res = getattr(client, method)(path)
        assert res.status_code == 401, (method, path, res.status_code)


def test_security_headers_present(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    client = TestClient(app)
    res = client.get("/api/health")
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert res.headers.get("x-frame-options") == "SAMEORIGIN"
    assert "camera=()" in (res.headers.get("permissions-policy") or "")
    assert "max-age=" in (res.headers.get("strict-transport-security") or "")
    assert res.headers.get("cache-control") == "no-store"


def test_upload_rejects_bad_magic(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    client = TestClient(app)
    files = {"file": ("evil.png", b"not-a-real-image", "image/png")}
    res = client.post("/api/admin/uploads", files=files, headers={"Authorization": _basic("strong-secret")})
    # Either 400/415 for bad content, or 401 if auth shape changes; must not be 200.
    assert res.status_code in {400, 415, 422}, res.status_code


def test_order_endpoints_require_telegram_auth():
    client = TestClient(app)
    res = client.get("/api/orders/my")
    assert res.status_code == 401
    res = client.post("/api/orders", json={})
    assert res.status_code in {401, 422}

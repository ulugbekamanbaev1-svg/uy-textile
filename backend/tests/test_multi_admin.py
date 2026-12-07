from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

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
    return urlencode(payload)


@pytest.fixture(autouse=True)
def _reset_limiters():
    for obj in vars(rate_limit).values():
        if isinstance(obj, rate_limit.SlidingWindowLimiter):
            with obj._lock:
                obj._hits.clear()
    with telegram_auth._seen_initdata_lock:
        telegram_auth._seen_initdata_hashes.clear()
    yield


def test_admin_telegram_ids_parses_multiple_ids_with_spaces(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", " 111111111 , 222222222 , , 333333333 ")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")

    assert telegram_auth.admin_telegram_ids() == {111111111, 222222222, 333333333}
    assert telegram_auth.is_admin_telegram_id(111111111) is True
    assert telegram_auth.is_admin_telegram_id(222222222) is True
    assert telegram_auth.is_admin_telegram_id(333333333) is True
    assert telegram_auth.is_admin_telegram_id(999999999) is False


def test_admin_telegram_ids_parses_quoted_and_semicolon_values(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "\"111111111; '222222222'\"")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")

    assert telegram_auth.admin_telegram_ids() == {111111111, 222222222}


def test_admin_telegram_ids_falls_back_to_legacy_single_id(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "111111111")

    assert telegram_auth.admin_telegram_ids() == {111111111}


def test_admin_telegram_ids_empty_denies_all(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")

    assert telegram_auth.admin_telegram_ids() == set()
    assert telegram_auth.is_admin_telegram_id(111111111) is False


@pytest.mark.asyncio
async def test_require_admin_accepts_first_and_second_admin_ids(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    first = _make_init_data("test-bot-token", user_id=111111111)
    second = _make_init_data("test-bot-token", user_id=222222222)

    assert await telegram_auth.require_admin(x_telegram_init_data=first, authorization=None) == 111111111
    assert await telegram_auth.require_admin(x_telegram_init_data=second, authorization=None) == 222222222


@pytest.mark.asyncio
async def test_require_admin_rejects_third_unlisted_admin_id(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    third = _make_init_data("test-bot-token", user_id=333333333)

    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=third, authorization=None)
    assert err.value.status_code == 403


@pytest.mark.asyncio
async def test_require_admin_rejects_invalid_signature_for_admin(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    bad = _make_init_data("wrong-token", user_id=222222222)

    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=bad, authorization=None)
    assert err.value.status_code == 401


@pytest.mark.asyncio
async def test_require_admin_rejects_expired_init_data_for_admin(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    expired = _make_init_data("test-bot-token", user_id=111111111, auth_date=int(time.time()) - 90000)

    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=expired, authorization=None)
    assert err.value.status_code == 401


@pytest.mark.asyncio
async def test_frontend_id_spoof_without_valid_init_data_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    # No signed initData, only an arbitrary claim in a different header should not grant access.
    with pytest.raises(HTTPException) as err:
        await telegram_auth.require_admin(x_telegram_init_data=None, authorization=None)
    assert err.value.status_code == 401


@pytest.fixture
def client(monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _noop_lifespan(_app):
        yield

    async def _override_get_db():
        yield None

    monkeypatch.setattr(app.router, "lifespan_context", _noop_lifespan)
    app.dependency_overrides[__import__('app.database', fromlist=['get_db']).get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_admin_session_endpoint_accepts_second_admin_init_data(client, monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    init_data = _make_init_data("test-bot-token", user_id=222222222)
    res = client.get("/api/auth/admin/session", headers={"X-Telegram-Init-Data": init_data})
    assert res.status_code == 200
    body = res.json()
    assert body["authenticated"] is True
    assert body["admin_id"] == 222222222
    assert body["auth_method"] == "telegram"


def test_admin_session_endpoint_rejects_unlisted_admin_init_data(client, monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    init_data = _make_init_data("test-bot-token", user_id=333333333)
    res = client.get("/api/auth/admin/session", headers={"X-Telegram-Init-Data": init_data})
    assert res.status_code == 200
    body = res.json()
    assert body["authenticated"] is False


def test_admin_session_endpoint_empty_admin_list_denies(client, monkeypatch):
    monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "")
    monkeypatch.setattr(settings, "ADMIN_TELEGRAM_ID", "")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
    monkeypatch.setattr(settings, "APP_ENV", "test")

    init_data = _make_init_data("test-bot-token", user_id=111111111)
    res = client.get("/api/auth/admin/session", headers={"X-Telegram-Init-Data": init_data})
    assert res.status_code == 200
    assert res.json()["authenticated"] is False


def test_admin_telegram_login_endpoint_accepts_second_admin(monkeypatch):
    # This endpoint needs DB for session creation; use the phase2-style DB fixture pattern.
    import asyncio
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from app.database import Base, get_db
    from app.models import AdminSession
    from contextlib import asynccontextmanager

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=[AdminSession.__table__]))
        Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with Session() as db:
            @asynccontextmanager
            async def _noop_lifespan(_app):
                yield
            async def _override_get_db():
                yield db
            monkeypatch.setattr(app.router, "lifespan_context", _noop_lifespan)
            app.dependency_overrides[get_db] = _override_get_db
            monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
            monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
            monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
            monkeypatch.setattr(settings, "APP_ENV", "test")
            try:
                with TestClient(app) as c:
                    init_data = _make_init_data("test-bot-token", user_id=222222222)
                    res = c.post("/api/auth/admin/telegram-login", json={"initData": init_data})
                    assert res.status_code == 200
                    body = res.json()
                    assert body["authenticated"] is True
                    assert body["admin_id"] == 222222222
                    assert body["auth_method"] == "telegram"
                    assert body["csrf_token"]
                    set_cookie = "; ".join(res.headers.get_list("set-cookie"))
                    assert "uy_admin_session=" in set_cookie
            finally:
                app.dependency_overrides.clear()
        await engine.dispose()

    asyncio.run(_run())


def test_admin_telegram_login_endpoint_rejects_unlisted_admin(monkeypatch):
    import asyncio
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from app.database import Base, get_db
    from app.models import AdminSession
    from contextlib import asynccontextmanager

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=[AdminSession.__table__]))
        Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        async with Session() as db:
            @asynccontextmanager
            async def _noop_lifespan(_app):
                yield
            async def _override_get_db():
                yield db
            monkeypatch.setattr(app.router, "lifespan_context", _noop_lifespan)
            app.dependency_overrides[get_db] = _override_get_db
            monkeypatch.setattr(settings, "BOT_TOKEN", "test-bot-token")
            monkeypatch.setattr(settings, "ADMIN_TELEGRAM_IDS", "111111111,222222222")
            monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)
            monkeypatch.setattr(settings, "APP_ENV", "test")
            try:
                with TestClient(app) as c:
                    init_data = _make_init_data("test-bot-token", user_id=333333333)
                    res = c.post("/api/auth/admin/telegram-login", json={"initData": init_data})
                    assert res.status_code == 403
            finally:
                app.dependency_overrides.clear()
        await engine.dispose()

    asyncio.run(_run())

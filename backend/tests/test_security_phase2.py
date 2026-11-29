from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import urlencode

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import AdminSession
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


@pytest_asyncio.fixture
async def db_session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'phase2.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_conn: Base.metadata.create_all(
                sync_conn, tables=[AdminSession.__table__]
            )
        )
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest.fixture(autouse=True)
def _reset_limiters():
    for obj in vars(rate_limit).values():
        if isinstance(obj, rate_limit.SlidingWindowLimiter):
            with obj._lock:
                obj._hits.clear()
    with telegram_auth._seen_initdata_lock:
        telegram_auth._seen_initdata_hashes.clear()
    yield


@pytest.fixture
def client(db_session, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _noop_lifespan(_app):
        yield

    async def _override_get_db():
        yield db_session

    monkeypatch.setattr(app.router, "lifespan_context", _noop_lifespan)
    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_admin_login_sets_httponly_session_and_csrf(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    res = client.post("/api/auth/admin/login", json={"password": "strong-secret"})
    assert res.status_code == 200
    data = res.json()
    assert data["authenticated"] is True
    assert data["csrf_token"]
    # Cookie should be set
    set_cookie = "; ".join(res.headers.get_list("set-cookie"))
    assert "uy_admin_session=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "uy_admin_csrf=" in set_cookie


def test_admin_session_endpoint_reports_authenticated(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    login = client.post("/api/auth/admin/login", json={"password": "strong-secret"})
    assert login.status_code == 200
    res = client.get("/api/auth/admin/session")
    assert res.status_code == 200
    assert res.json()["authenticated"] is True


def test_admin_logout_revokes_session(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    login = client.post("/api/auth/admin/login", json={"password": "strong-secret"})
    csrf = login.json()["csrf_token"]
    res = client.post("/api/auth/admin/logout", headers={"X-CSRF-Token": csrf})
    assert res.status_code == 200
    # After logout, session endpoint should report not authenticated
    status = client.get("/api/auth/admin/session")
    assert status.status_code == 200
    assert status.json()["authenticated"] is False


def test_cookie_session_requires_csrf_for_unsafe_admin_request(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    login = client.post("/api/auth/admin/login", json={"password": "strong-secret"})
    assert login.status_code == 200

    # Unsafe admin endpoint without CSRF header should be rejected.
    res = client.post("/api/notifications/test")
    assert res.status_code == 403
    assert "CSRF" in res.text or "csrf" in res.text.lower()


def test_admin_login_rejects_wrong_password(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "strong-secret")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "ADMIN_DEV_BYPASS", False)

    res = client.post("/api/auth/admin/login", json={"password": "wrong"})
    assert res.status_code == 401


def test_cors_preflight_allows_csrf_header(client):
    origin = settings.cors_origins_list[0] if settings.cors_origins_list else "http://localhost:5173"
    res = client.options(
        "/api/auth/admin/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-csrf-token",
        },
    )
    assert res.status_code in (200, 204)
    allow_headers = res.headers.get("access-control-allow-headers", "").lower()
    assert "x-csrf-token" in allow_headers


def test_rate_limit_fallback_without_redis_url(monkeypatch):
    monkeypatch.setattr(settings, "REDIS_URL", "")
    limiter = rate_limit.SlidingWindowLimiter(limit=2, window_seconds=60, name="test-no-redis")
    assert limiter.allow("k") is True
    assert limiter.allow("k") is True
    assert limiter.allow("k") is False
    assert limiter._redis is None


def test_rate_limit_fallback_when_redis_unavailable(monkeypatch):
    class _BadRedisClient:
        def ping(self):
            raise RuntimeError("down")

    class _BadRedisModule:
        class Redis:
            @staticmethod
            def from_url(*args, **kwargs):
                return _BadRedisClient()

    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:6399/0")
    monkeypatch.setattr(rate_limit, "redis_sync", _BadRedisModule)
    limiter = rate_limit.SlidingWindowLimiter(limit=2, window_seconds=60, name="test-bad-redis")
    # Should fall back to memory, not crash
    assert limiter._redis is None
    assert limiter.allow("k") is True
    assert limiter.allow("k") is True
    assert limiter.allow("k") is False


def test_rate_limit_runtime_redis_error_falls_back_to_memory(monkeypatch):
    class _FlakyRedisClient:
        def ping(self):
            return True
        def incr(self, key):
            raise RuntimeError("redis lost")
        def expire(self, key, ttl):
            return True

    class _FlakyRedisModule:
        class Redis:
            @staticmethod
            def from_url(*args, **kwargs):
                return _FlakyRedisClient()

    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:6399/0")
    monkeypatch.setattr(rate_limit, "redis_sync", _FlakyRedisModule)
    limiter = rate_limit.SlidingWindowLimiter(limit=2, window_seconds=60, name="test-flaky-redis")
    assert limiter.allow("k") is True  # falls back to memory on runtime error
    assert limiter._redis is None

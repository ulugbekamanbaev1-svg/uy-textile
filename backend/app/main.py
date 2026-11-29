import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app import models  # noqa: F401
from app.config import settings
from app.database import Base, engine
from app.routers import admin, admin_analytics, admin_calendar, admin_currency, admin_referral, admin_telegram_users, admin_vip, analytics, auth, cart, catalog, currency, notifications, orders, qr, referral, store, vip
from app.seed import seed_data
from app.services.analytics_cleanup import analytics_maintenance_loop
from app.services.cart_reminders import cart_reminder_loop
from app.services.currency_refresh import currency_refresh_loop
from app.services.push_notifications import notification_retry_loop

# ВАЖНО: __file__ с двумя подчеркиваниями!
STATIC_DIR = Path(__file__).resolve().parent / "static"

@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

        await connection.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS in_stock BOOLEAN NOT NULL DEFAULT TRUE"))
        await connection.execute(text("ALTER TABLE products ADD COLUMN IF NOT EXISTS purchase_price INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS hero_title_ru VARCHAR(160) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS hero_title_uz VARCHAR(160) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS hero_title_uzc VARCHAR(160) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS hero_text_ru TEXT NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS hero_text_uz TEXT NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS hero_text_uzc TEXT NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS banner_active BOOLEAN NOT NULL DEFAULT FALSE, ADD COLUMN IF NOT EXISTS banner_text_ru VARCHAR(200) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS banner_text_uz VARCHAR(200) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS banner_text_uzc VARCHAR(200) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS banner_category VARCHAR(80) NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS logo_url VARCHAR(255) NOT NULL DEFAULT '', ADD COLUMN IF NOT EXISTS store_latitude DOUBLE PRECISION, ADD COLUMN IF NOT EXISTS store_longitude DOUBLE PRECISION"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS cart_reminders_enabled BOOLEAN NOT NULL DEFAULT TRUE, ADD COLUMN IF NOT EXISTS cart_reminder_day_enabled BOOLEAN NOT NULL DEFAULT TRUE, ADD COLUMN IF NOT EXISTS cart_reminder_evening_enabled BOOLEAN NOT NULL DEFAULT TRUE"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS referral_enabled BOOLEAN NOT NULL DEFAULT TRUE, ADD COLUMN IF NOT EXISTS referral_reward_amount INTEGER NOT NULL DEFAULT 50000"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS delivery_districts TEXT NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS delivery_district VARCHAR(120) NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS vip_criterion VARCHAR(20) NOT NULL DEFAULT 'amount', ADD COLUMN IF NOT EXISTS vip_silver_threshold INTEGER NOT NULL DEFAULT 0, ADD COLUMN IF NOT EXISTS vip_gold_threshold INTEGER NOT NULL DEFAULT 1000000, ADD COLUMN IF NOT EXISTS vip_platinum_threshold INTEGER NOT NULL DEFAULT 3000000, ADD COLUMN IF NOT EXISTS vip_diamond_threshold INTEGER NOT NULL DEFAULT 7000000"))
        await connection.execute(text("ALTER TABLE store_settings ADD COLUMN IF NOT EXISTS analytics_enabled BOOLEAN NOT NULL DEFAULT TRUE, ADD COLUMN IF NOT EXISTS analytics_retention_days INTEGER NOT NULL DEFAULT 30"))

        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS referral_code VARCHAR(32)"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_by_user_id INTEGER"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS referred_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS vip_level VARCHAR(20) NOT NULL DEFAULT 'silver'"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS vip_updated_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS bot_started_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS first_mini_app_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_mini_app_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS last_bot_activity_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS mini_app_visits_count INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS bot_starts_count INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS sessions_count INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS registration_source VARCHAR(32) NOT NULL DEFAULT 'unknown'"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_recovered BOOLEAN NOT NULL DEFAULT FALSE"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS recovered_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS recovery_note TEXT"))
        await connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_referral_code ON users (referral_code)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_users_referred_by_user_id ON users (referred_by_user_id)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_users_vip_level ON users (vip_level)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_users_last_seen_at ON users (last_seen_at)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_users_registration_source ON users (registration_source)"))

        await connection.execute(text("ALTER TABLE order_items ADD COLUMN IF NOT EXISTS meters NUMERIC(10, 2), ADD COLUMN IF NOT EXISTS pricing_type VARCHAR(20) NOT NULL DEFAULT 'piece', ADD COLUMN IF NOT EXISTS image_url VARCHAR(255) NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS qr_label VARCHAR(64)"))
        await connection.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS planned_delivery_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE orders ADD COLUMN IF NOT EXISTS sewing_at TIMESTAMPTZ"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_orders_qr_label ON orders (qr_label)"))

        # --- Order Sound & Push Notifications ---
        await connection.execute(text("ALTER TABLE notification_settings ADD COLUMN IF NOT EXISTS repeat_signal INTEGER NOT NULL DEFAULT 1"))
        await connection.execute(text("ALTER TABLE notification_settings ADD COLUMN IF NOT EXISTS repeat_interval_seconds INTEGER NOT NULL DEFAULT 15"))
        await connection.execute(text("ALTER TABLE notification_settings ADD COLUMN IF NOT EXISTS vapid_public_key TEXT NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE notification_settings ADD COLUMN IF NOT EXISTS vapid_private_key TEXT NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE push_devices ADD COLUMN IF NOT EXISTS user_agent VARCHAR(400) NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE push_devices ADD COLUMN IF NOT EXISTS failed_count INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE push_devices ADD COLUMN IF NOT EXISTS last_error TEXT NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE push_devices ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"))
        await connection.execute(text("ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS payload TEXT NOT NULL DEFAULT ''"))
        await connection.execute(text("ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0"))
        await connection.execute(text("ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS next_retry_at TIMESTAMPTZ"))
        await connection.execute(text("ALTER TABLE notification_logs ADD COLUMN IF NOT EXISTS dedupe_key VARCHAR(160)"))
        await connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_notification_logs_dedupe_key ON notification_logs (dedupe_key)"))
        await connection.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_push_devices_endpoint ON push_devices (endpoint)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_push_devices_admin_id ON push_devices (admin_id)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_logs_order_id ON notification_logs (order_id)"))
        await connection.execute(text("CREATE INDEX IF NOT EXISTS ix_notification_logs_delivery_status ON notification_logs (delivery_status)"))

        await connection.execute(text("""
            UPDATE order_items AS oi
            SET image_url = COALESCE(NULLIF(p.image_url, ''), (
                SELECT pi.url FROM product_images pi
                WHERE pi.product_id = p.id
                ORDER BY pi.sort_order, pi.id
                LIMIT 1
            ), '')
            FROM products p
            WHERE (oi.image_url IS NULL OR oi.image_url = '')
              AND oi.product_id = p.id
        """))

    await seed_data()

    startup_logger = logging.getLogger(__name__)
    if settings.APP_ENV == "production":
        if settings.ADMIN_DEV_BYPASS:
            startup_logger.error("ADMIN_DEV_BYPASS is enabled in production; refusing dev bypass.")
        if (settings.ADMIN_PASSWORD or "") in {"", "admin123"}:
            startup_logger.error(
                "ADMIN_PASSWORD is empty/default in production; password admin login is disabled until a strong ADMIN_PASSWORD is set."
            )
        if not settings.BOT_TOKEN:
            startup_logger.warning("BOT_TOKEN is not configured; Telegram auth/bot features will not work.")

    stop_event = asyncio.Event()
    reminder_task = asyncio.create_task(cart_reminder_loop(stop_event))
    currency_task = asyncio.create_task(currency_refresh_loop(stop_event))
    analytics_task = asyncio.create_task(analytics_maintenance_loop(stop_event))
    notification_task = asyncio.create_task(notification_retry_loop(stop_event))
    tasks = (reminder_task, currency_task, analytics_task, notification_task)
    try:
        yield
    finally:
        stop_event.set()
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        await engine.dispose()

app = FastAPI(
    title=settings.APP_NAME,
    description="Farrux shop (Hozorosp) online store API",
    version="1.0.0",
    lifespan=lifespan,
)

import logging

from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception(
        "Unhandled exception: %s %s",
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )

# Разрешаем заголовок авторизации и Telegram initData (нужен админке и Mini App)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Telegram-Init-Data", "X-CSRF-Token"],
    expose_headers=["Content-Disposition"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault(
        "Permissions-Policy",
        "camera=(), microphone=(), geolocation=(), payment=()",
    )
    # API should not be cached by shared browsers/proxies by default.
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.APP_ENV == "production":
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response

app.include_router(auth.router)
app.include_router(catalog.router)
app.include_router(cart.router)
app.include_router(orders.router)
app.include_router(store.router)
app.include_router(qr.public_router)
app.include_router(referral.router)
app.include_router(vip.router)
app.include_router(currency.router)
app.include_router(analytics.router)

# Защищенный маршрут: пароль админки (Basic) ИЛИ Telegram initData владельца
app.include_router(admin.router)
app.include_router(qr.admin_router)
app.include_router(admin_referral.router)
app.include_router(admin_vip.router)
app.include_router(admin_calendar.router)
app.include_router(admin_currency.router)
app.include_router(admin_analytics.router)
app.include_router(admin_telegram_users.router)
app.include_router(notifications.router)

app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/")
async def root():
    return {
        "name": "Farrux shop (Hozorosp)",
        "message": "Welcome to Farrux shop (Hozorosp) API",
        "status": "running",
    }

@app.get("/api/health")
async def health():
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return {
            "status": "healthy",
            "database": "connected",
            "application": "Farrux shop (Hozorosp)",
        }
    except Exception:
        return {
            "status": "unhealthy",
            "database": "disconnected",
        }

@app.get("/api")
async def api_info():
    return {
        "project": "Farrux shop (Hozorosp)",
        "version": "1.0.0",
        "environment": settings.APP_ENV,
    }
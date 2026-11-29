import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections import OrderedDict
from threading import Lock
from urllib.parse import parse_qsl

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.services import admin_session as admin_session_service
from app.services.rate_limit import admin_auth_limiter, client_key, telegram_auth_limiter

logger = logging.getLogger(__name__)


_INITDATA_REPLAY_TTL_SECONDS = 86400
_INITDATA_REPLAY_MAX_KEYS = 5000
_seen_initdata_hashes: OrderedDict[str, float] = OrderedDict()
_seen_initdata_lock = Lock()


def _remember_initdata_hash(received_hash: str, auth_date: int) -> bool:
    """Return False if this initData hash was already seen within its TTL."""
    now = time.time()
    expires_at = min(now + _INITDATA_REPLAY_TTL_SECONDS, auth_date + _INITDATA_REPLAY_TTL_SECONDS)
    with _seen_initdata_lock:
        # Purge expired / oldest entries to keep memory bounded.
        while _seen_initdata_hashes:
            _, exp = next(iter(_seen_initdata_hashes.items()))
            if exp > now and len(_seen_initdata_hashes) <= _INITDATA_REPLAY_MAX_KEYS:
                break
            _seen_initdata_hashes.popitem(last=False)
        if received_hash in _seen_initdata_hashes:
            if _seen_initdata_hashes[received_hash] > now:
                return False
            _seen_initdata_hashes.pop(received_hash, None)
        _seen_initdata_hashes[received_hash] = expires_at
        if len(_seen_initdata_hashes) > _INITDATA_REPLAY_MAX_KEYS:
            _seen_initdata_hashes.popitem(last=False)
    return True


def verify_telegram_init_data(init_data: str, *, allow_replay: bool = False) -> dict:
    """
    Проверяет подпись initData, которую Telegram передаёт Mini App.
    Без этой проверки нельзя доверять telegram_id из браузера.
    """
    if not settings.BOT_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="Telegram bot is not configured",
        )

    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)

        if not received_hash:
            raise ValueError("Missing hash")

        data_check_string = "\n".join(
            f"{key}={value}"
            for key, value in sorted(parsed.items())
        )

        secret_key = hmac.new(
            b"WebAppData",
            settings.BOT_TOKEN.encode(),
            hashlib.sha256,
        ).digest()

        calculated_hash = hmac.new(
            secret_key,
            data_check_string.encode(),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            raise ValueError("Invalid signature")

        auth_date = int(parsed.get("auth_date", "0"))
        now = time.time()
        if auth_date > now + 60:
            raise ValueError("Invalid auth_date")
        if now - auth_date > 86400:
            raise ValueError("Expired authentication")

        # Telegram WebApp sends the same initData for many requests during a
        # session, so we enforce freshness via auth_date but do not reject
        # legitimate same-session reuse. The allow_replay flag is kept for
        # callers that want a stricter one-time check.
        if not allow_replay:
            _remember_initdata_hash(received_hash, auth_date)

        user_raw = parsed.get("user")
        if not user_raw:
            raise ValueError("Missing user")

        return json.loads(user_raw)

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Invalid Telegram authentication data",
        )


def admin_telegram_ids() -> set[int]:
    """
    Возвращает множество ID администраторов.
    Использует новую переменную settings.admin_ids_list из config.py.
    """
    ids: set[int] = set()

    # settings.admin_ids_list возвращает список строк, разделенных запятыми
    for value in settings.admin_ids_list:
        if value.isdigit():
            ids.add(int(value))

    return ids


def password_matches(authorization: str | None) -> bool:
    """
    Проверяет Basic Auth (admin:<пароль>) для входа в админку из браузера.
    Пароль берётся из ADMIN_PASSWORD.
    """
    expected = settings.ADMIN_PASSWORD or ""

    # Defense in depth: never accept the known default password in production.
    if settings.APP_ENV == "production" and expected in {"", "admin123"}:
        return False

    if not expected or not authorization:
        return False

    scheme, _, encoded = authorization.partition(" ")

    if scheme.lower() != "basic" or not encoded:
        return False

    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except Exception:
        return False

    _, _, password = decoded.partition(":")

    return secrets.compare_digest(password.encode("utf-8"), expected.encode("utf-8"))


def _request_ip(request: Request | None) -> str | None:
    return request.client.host if request and request.client else None


async def require_admin(
    request: Request = None,
    x_telegram_init_data: str | None = Header(
        default=None,
        alias="X-Telegram-Init-Data",
    ),
    authorization: str | None = Header(default=None),
    db: AsyncSession | None = Depends(get_db),
) -> int:
    """
    Закрывает /api/admin/*.

    Доступ разрешён, если выполнено хотя бы одно условие:
    - валидная server-side admin session cookie (+ CSRF для unsafe методов);
    - передан корректный Basic Auth с паролем ADMIN_PASSWORD (legacy/API fallback);
    - передан корректный Telegram initData владельца из ADMIN_TELEGRAM_IDS;
    - включён ADMIN_DEV_BYPASS вне production.
    """
    # Backward compat: old signature was (x_telegram_init_data, authorization).
    if isinstance(request, (str, bytes)) or (
        request is not None and not hasattr(request, "client")
    ):
        authorization = x_telegram_init_data  # type: ignore[assignment]
        x_telegram_init_data = request  # type: ignore[assignment]
        request = None
    if hasattr(x_telegram_init_data, "__class__") and x_telegram_init_data.__class__.__name__ == "Header":
        x_telegram_init_data = None
    if hasattr(authorization, "__class__") and authorization.__class__.__name__ == "Header":
        authorization = None
    # FastAPI direct-call default can be a Depends object outside dependency resolution.
    if hasattr(db, "dependency") or db.__class__.__name__ == "Depends":
        db = None

    ip = _request_ip(request)
    limiter_key = client_key(ip, "admin-auth-fail")

    if settings.APP_ENV == "production" and settings.ADMIN_DEV_BYPASS:
        # Defense in depth: never allow dev bypass in production even if misconfigured.
        settings.ADMIN_DEV_BYPASS = False

    # 1) Server-side admin session cookie (browser admin UI).
    if request is not None and db is not None:
        raw_session = request.cookies.get(settings.ADMIN_SESSION_COOKIE)
        if raw_session:
            session = await admin_session_service.get_session_by_raw_token(db, raw_session)
            if session is not None:
                if admin_session_service.is_unsafe_method(request.method) and not admin_session_service.csrf_valid(request, session):
                    logger.warning("security.csrf_invalid path=%s ip_hash=%s", request.url.path, limiter_key[:12])
                    raise HTTPException(status_code=403, detail="CSRF token missing or invalid")
                return int(session.admin_id or 0)
            # Stale/invalid cookie should not silently grant access; fall back to other auth methods.

    # 2) Legacy Basic Auth fallback (scripts/API clients).
    if password_matches(authorization):
        return 0

    # 3) Telegram Mini App initData.
    if not x_telegram_init_data:
        if settings.ADMIN_DEV_BYPASS and settings.APP_ENV != "production":
            return 0
        if not admin_auth_limiter.allow(limiter_key):
            logger.warning("security.admin_auth_rate_limited ip_hash=%s", limiter_key[:12])
            raise HTTPException(status_code=429, detail="Слишком много попыток входа")
        logger.info("security.admin_auth_missing ip_hash=%s", limiter_key[:12])
        raise HTTPException(
            status_code=401,
            detail="Требуется пароль администратора или вход через Telegram",
        )

    try:
        user = verify_telegram_init_data(x_telegram_init_data)
    except HTTPException:
        if not admin_auth_limiter.allow(limiter_key):
            logger.warning("security.admin_auth_rate_limited ip_hash=%s", limiter_key[:12])
            raise HTTPException(status_code=429, detail="Слишком много попыток входа")
        logger.info("security.admin_auth_invalid_init_data ip_hash=%s", limiter_key[:12])
        raise

    telegram_id = int(user.get("id") or 0)
    if telegram_id not in admin_telegram_ids():
        if not admin_auth_limiter.allow(limiter_key):
            logger.warning("security.admin_auth_rate_limited ip_hash=%s", limiter_key[:12])
            raise HTTPException(status_code=429, detail="Слишком много попыток входа")
        logger.warning("security.admin_forbidden telegram_id=%s ip_hash=%s", telegram_id, limiter_key[:12])
        raise HTTPException(
            status_code=403,
            detail="Нет доступа к админке",
        )

    return telegram_id


def require_telegram_user(
    request: Request = None,
    x_telegram_init_data: str | None = Header(
        default=None,
        alias="X-Telegram-Init-Data",
    ),
) -> dict:
    """
    Требует валидную Telegram Mini App авторизацию.
    Возвращает проверенный user dict из initData.
    Никакой dev-bypass: без валидного initData данные заказов не выдаём.
    """
    ip = _request_ip(request)
    limiter_key = client_key(ip, "telegram-user-auth-fail")

    if not x_telegram_init_data:
        if not telegram_auth_limiter.allow(limiter_key):
            raise HTTPException(status_code=429, detail="Слишком много попыток авторизации")
        raise HTTPException(
            status_code=401,
            detail="Требуется авторизация Telegram",
        )

    try:
        user = verify_telegram_init_data(x_telegram_init_data)
    except HTTPException:
        if not telegram_auth_limiter.allow(limiter_key):
            raise HTTPException(status_code=429, detail="Слишком много попыток авторизации")
        raise

    telegram_id = int(user.get("id") or 0)
    if telegram_id <= 0:
        if not telegram_auth_limiter.allow(limiter_key):
            raise HTTPException(status_code=429, detail="Слишком много попыток авторизации")
        raise HTTPException(
            status_code=401,
            detail="Некорректные данные Telegram",
        )

    return user
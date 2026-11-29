"""Простое ограничение частоты запросов без хранения IP-адресов.

IP-адрес хешируется с случайной солью процесса и живёт только в памяти.
Ни хеш, ни IP не записываются в базу и не попадают в QR-аналитику.

Phase 2: optional Redis backend for distributed rate limiting. If REDIS_URL is
not configured or redis package is unavailable, the in-memory sliding window
is used (single-process only).
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import threading
import time
from collections import deque

from app.config import settings

logger = logging.getLogger(__name__)
_PROCESS_SALT = secrets.token_hex(16)

try:
    import redis as redis_sync  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    redis_sync = None


def client_key(client_host: str | None, extra: str = "") -> str:
    raw = f"{client_host or 'unknown'}:{extra}".encode("utf-8")
    return hashlib.sha256(_PROCESS_SALT.encode("utf-8") + raw).hexdigest()


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: int, max_keys: int = 10_000, name: str = ""):
        self.limit = max(1, int(limit))
        self.window = max(1, int(window_seconds))
        self.max_keys = max(100, int(max_keys))
        self.name = name or "rl"
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._redis = self._build_redis()

    def _build_redis(self):
        url = (settings.REDIS_URL or "").strip()
        if not url or redis_sync is None:
            return None
        try:
            client = redis_sync.Redis.from_url(url, decode_responses=True, socket_timeout=1.5)
            client.ping()
            logger.info("Rate limiter '%s' using Redis backend", self.name)
            return client
        except Exception:
            logger.warning("Rate limiter '%s' failed to connect Redis; falling back to memory", self.name)
            return None

    def allow(self, key: str) -> bool:
        if self._redis is not None:
            try:
                return self._allow_redis(key)
            except Exception:
                logger.warning("Rate limiter '%s' Redis error; falling back to memory", self.name)
                self._redis = None
        return self._allow_memory(key)

    def _allow_memory(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window
        with self._lock:
            if len(self._hits) > self.max_keys:
                for old_key in list(self._hits)[: self.max_keys // 4]:
                    self._hits.pop(old_key, None)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] < cutoff:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True

    def _allow_redis(self, key: str) -> bool:
        # Simple fixed-window counter in Redis. Good enough for practical distributed limiting.
        bucket = int(time.time() // self.window)
        redis_key = f"rl:{self.name}:{bucket}:{key}"
        count = self._redis.incr(redis_key)
        if count == 1:
            self._redis.expire(redis_key, self.window + 5)
        return int(count) <= self.limit


# Публичные маршруты QR: щедрые лимиты, но защищают от простого флуда.
qr_scan_limiter = SlidingWindowLimiter(limit=90, window_seconds=60, name="qr-scan")
qr_event_limiter = SlidingWindowLimiter(limit=60, window_seconds=60, name="qr-event")
# Админские выгрузки QR (PNG/SVG/PDF) — дорогие операции.
qr_download_limiter = SlidingWindowLimiter(limit=60, window_seconds=60, name="qr-download")
# Пользовательские запросы заказов: защита от перебора/флуда.
order_read_limiter = SlidingWindowLimiter(limit=60, window_seconds=60, name="order-read")
order_claim_limiter = SlidingWindowLimiter(limit=10, window_seconds=600, name="order-claim")
# Currency: ручное обновление и конвертер.
currency_refresh_limiter = SlidingWindowLimiter(limit=3, window_seconds=60, name="currency-refresh")
currency_convert_limiter = SlidingWindowLimiter(limit=60, window_seconds=60, name="currency-convert")

# Visitor Analytics: ключ — visitor_uuid/session_uuid, не IP.
analytics_session_limiter = SlidingWindowLimiter(limit=10, window_seconds=60, name="analytics-session")
analytics_heartbeat_limiter = SlidingWindowLimiter(limit=20, window_seconds=60, name="analytics-heartbeat")
analytics_event_limiter = SlidingWindowLimiter(limit=120, window_seconds=60, name="analytics-event")
analytics_consent_limiter = SlidingWindowLimiter(limit=20, window_seconds=60, name="analytics-consent")
analytics_identify_limiter = SlidingWindowLimiter(limit=10, window_seconds=60, name="analytics-identify")

# Auth hardening: brute-force / spam protection.
admin_auth_limiter = SlidingWindowLimiter(limit=20, window_seconds=60, name="admin-auth")
telegram_auth_limiter = SlidingWindowLimiter(limit=30, window_seconds=60, name="telegram-auth")
order_create_limiter = SlidingWindowLimiter(limit=15, window_seconds=60, name="order-create")

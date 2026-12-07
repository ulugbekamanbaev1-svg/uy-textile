from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    APP_NAME: str = "Farrux shop (Hozorosp) API"
    APP_ENV: str = "development"

    DATABASE_URL: str

    BOT_TOKEN: str = ""

    # Поддерживаем и старое имя, и новое (список через запятую).
    ADMIN_TELEGRAM_ID: str = ""
    ADMIN_TELEGRAM_IDS: str = ""

    # Пароль для входа в админку через браузер (Basic Auth).
    # В production обязательно задайте свой пароль в переменных окружения.
    ADMIN_PASSWORD: str = "admin123"

    FRONTEND_URL: str = "http://localhost:5173"
    ADMIN_URL: str = "http://localhost:5174"

    # Публичный HTTPS-адрес витрины для кнопки Mini App в боте.
    # Если пусто, используется FRONTEND_URL.
    WEBAPP_URL: str = ""

    # Публичный адрес backend (для ссылок на /static, например в Telegram).
    # Если пусто, используется первый origin из CORS_ORIGINS, начинающийся с https://
    PUBLIC_API_URL: str = ""

    # ---------- Farrux Shop QR Premium ----------
    # Постоянный токен QR-кода. Менять его нельзя: уже напечатанные этикетки
    # перестанут работать. Он попадает в ссылку /qr?t=<token>.
    QR_TOKEN: str = "farrux"

    # Публичный HTTPS-адрес backend, на котором живёт /qr.
    # Если пусто, используется PUBLIC_API_URL, затем первый https-origin из CORS_ORIGINS.
    QR_PUBLIC_BASE_URL: str = ""

    # Полный URL, куда перенаправляет /qr. Если задан, используется вместо
    # автоматической ссылки https://t.me/<bot>?startapp=qr_<token>.
    # Позволяет сменить конечный адрес Telegram без перепечатывания QR.
    QR_TELEGRAM_URL: str = ""

    # Username Telegram-бота без @. Если пусто, backend один раз запросит
    # getMe у Telegram Bot API (BOT_TOKEN уже есть в настройках).
    TELEGRAM_BOT_USERNAME: str = "uytextile_hozorospbot"

    # Сколько дней хранить QR-атрибуцию заказа после открытия Mini App.
    QR_ATTRIBUTION_DAYS: int = 30

    # Размеры этикеток по умолчанию (мм). Можно переопределить в запросе.
    QR_HANGTAG_WIDTH_MM: float = 50
    QR_HANGTAG_HEIGHT_MM: float = 80
    QR_STICKER_WIDTH_MM: float = 50
    QR_STICKER_HEIGHT_MM: float = 50
    QR_LABEL_MARGIN_MM: float = 3

    # Открывать админку без Telegram в dev-режиме (в production всегда False).
    ADMIN_DEV_BYPASS: bool = True

    MAX_UPLOAD_MB: int = 5
    CART_REMINDER_DELAY_MINUTES: int = 60

    # --- Visitor Analytics (first-party) ---
    # Глобальный выключатель сбора. Отключается также в настройках магазина.
    ANALYTICS_ENABLED: bool = True
    # Сколько дней хранить аналитические данные (очистка раз в сутки).
    ANALYTICS_RETENTION_DAYS: int = 30
    # Посетитель считается онлайн, если активность была в этом окне.
    ANALYTICS_ONLINE_SECONDS: int = 120
    # Периодичность heartbeat на фронте (секунды).
    ANALYTICS_HEARTBEAT_SECONDS: int = 30
    # Сессия закрывается фоновым циклом после стольких минут без активности.
    ANALYTICS_SESSION_IDLE_MINUTES: int = 30
    # Версия текста согласия; меняется при изменении политики.
    ANALYTICS_CONSENT_VERSION: str = "1"
    # Максимальный размер event_data в байтах (после очистки).
    ANALYTICS_MAX_EVENT_BYTES: int = 4096

    # --- Order Sound & Push Notifications ---
    # VAPID keys for Web Push. If both are empty, the backend generates a pair
    # once and stores it in PostgreSQL (the private key is never sent to clients).
    VAPID_PUBLIC_KEY: str = ""
    VAPID_PRIVATE_KEY: str = ""
    VAPID_SUBJECT: str = "mailto:admin@uytextile.uz"
    # How many failed delivery attempts a notification may make.
    NOTIFICATION_MAX_ATTEMPTS: int = 3
    # Delay before the background retry worker looks at failed notifications.
    NOTIFICATION_RETRY_SECONDS: int = 60
    # Default repeat signal settings.
    NOTIFICATION_REPEAT_SIGNAL: int = 1
    NOTIFICATION_REPEAT_INTERVAL_SECONDS: int = 15

    # --- Security hardening ---
    ADMIN_SESSION_TTL_HOURS: int = 12
    ADMIN_SESSION_COOKIE: str = "uy_admin_session"
    ADMIN_CSRF_COOKIE: str = "uy_admin_csrf"
    ADMIN_CSRF_HEADER: str = "X-CSRF-Token"
    # Optional distributed rate limiting backend. If empty, in-memory limiter is used.
    REDIS_URL: str = ""

    # --- Farrux Currency ---
    CURRENCY_ENABLED: bool = True
    CURRENCY_PROVIDER: str = "wasyt"
    CURRENCY_API_BASE_URL: str = "https://api.wasyt.uz"
    CURRENCY_REFRESH_MINUTES: int = 15
    CURRENCY_REQUEST_TIMEOUT: int = 15
    CURRENCY_MANUAL_REFRESH_SECONDS: int = 60

    CORS_ORIGINS: str = (
        "http://localhost:5173,http://localhost:5174,"
        "http://127.0.0.1:5173,http://127.0.0.1:5174"
    )

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]

    @property
    def admin_ids_list(self) -> list[str]:
        """Parse admin Telegram IDs from env.

        Supports ADMIN_TELEGRAM_IDS (preferred, comma/semicolon separated)
        and legacy ADMIN_TELEGRAM_ID. Strips whitespace and accidental quotes.
        """
        raw = (self.ADMIN_TELEGRAM_IDS or self.ADMIN_TELEGRAM_ID or "").strip()
        if not raw:
            return []
        # Allow common formats: "123,456", "'123, 456'", one-per-line, semicolons.
        normalized = raw.replace(";", ",").replace("\n", ",").replace("\r", ",")
        values: list[str] = []
        for token in normalized.split(","):
            value = token.strip().strip("\"'").strip()
            if value:
                values.append(value)
        return values

    @property
    def admin_telegram_id(self) -> int | None:
        for value in self.admin_ids_list:
            if value.lstrip("-").isdigit():
                return int(value)
        return None

    @property
    def admin_telegram_ids_set(self) -> set[int]:
        ids: set[int] = set()
        for value in self.admin_ids_list:
            if value.lstrip("-").isdigit():
                ids.add(int(value))
        return ids


settings = Settings()
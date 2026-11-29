# SECURITY_AUDIT_PHASE_2.md — Uy Textile

Дата: 2026-11-30  
Ветка: `security-hardening` (продолжение после Phase 1, commit `92684ca`)  
Ограничения: без push/merge/deploy, без изменения production secrets, без destructive-действий по production DB.

## 1. Что исправлено

### 1.1 HttpOnly Authentication (admin)
- Добавлена server-side admin session модель: `backend/app/models/admin_session.py` (`AdminSession`, hash-only token storage, CSRF token, expiry, revoke).
- Сервис сессий: `backend/app/services/admin_session.py` — создание/валидация/отзыв, HttpOnly session cookie, readable CSRF cookie, `SameSite=None; Secure` в production, `Lax` в dev.
- Auth endpoints: `backend/app/routers/auth.py`
  - `POST /api/auth/admin/login` — проверка пароля, rate limit, создание сессии, установка cookies.
  - `POST /api/auth/admin/logout` — требует admin auth, отзывает сессию, очищает cookies.
  - `GET /api/auth/admin/session` — статус сессии / Telegram admin fallback.
- `require_admin` (`backend/app/services/telegram_auth.py`) теперь принимает: валидную server-side session cookie + CSRF для unsafe методов, либо legacy Basic Auth, либо Telegram initData, либо dev bypass только вне production.
- Frontend admin: `admin/src/services/adminApi.js`, `admin/src/components/LoginScreen.jsx`, `admin/src/App.jsx`, `admin/src/components/QrPanel.jsx` — логин через `/api/auth/admin/login`, `credentials: 'include'`, CSRF header для unsafe запросов, session check через `/api/auth/admin/session`, пароль не сохраняется в localStorage/sessionStorage.
- CSRF: для cookie-auth unsafe методов требуется `X-CSRF-Token` заголовок. Найденный во время реализации дефект (fallback принятия CSRF из cookie) исправлен: принимается только явный header.

### 1.2 Distributed Rate Limiting
- `backend/app/services/rate_limit.py` переработан: тот же интерфейс `SlidingWindowLimiter`, опциональный Redis backend при `REDIS_URL` + наличии `redis` пакета; fallback на in-memory при отсутствии/ошибке Redis.
- Ограничение: Redis backend использует fixed-window counter; in-memory — sliding window в одном процессе. Для multi-instance Render нужен `REDIS_URL`.
- Добавлено в конфиг/env: `REDIS_URL` (`backend/app/config.py`, `backend/.env.example`), зависимость `redis>=5.0.0` в `backend/requirements.txt`.

### 1.3 Telegram Authentication
- Усилено в `backend/app/services/telegram_auth.py`: отклонение будущего `auth_date` (+60s skew), сохранена проверка устаревания 24h, HMAC + `compare_digest`, привязка admin Telegram ID через `admin_telegram_ids()`.
- Same-session reuse initData не блокируется жёстко, чтобы не ломать Telegram Mini App (initData отправляется на многие запросы). Это задокументированный компромисс; freshness ограничена auth_date.
- Добавлен rate limit на неудачные Telegram auth попытки (Phase 1) и сохранён.

### 1.4 Content Security Policy
- Добавлен `Content-Security-Policy-Report-Only` в `frontend/public/_headers` и `admin/public/_headers`.
- Политика: `default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; connect-src 'self' https: wss:; font-src 'self' data:; worker-src 'self' blob:; manifest-src 'self'; base-uri 'self'; object-src 'none'`.
- Это Report-Only: не ломает работу, но даёт сигнал о нарушениях. Перед Enforce нужно проверить Telegram WebApp, PWA, push, admin SPA, внешние картинки.

### 1.5 PostgreSQL Backup & Recovery
- Проверены существующие скрипты: `scripts/backup-db.ps1`, `scripts/restore-db.ps1`, `.bat` обёртки. Текущие скрипты ориентированы на локальный `.postgres` setup.
- Production-данные не изменялись. Полный restore на живой production DB не выполнялся.
- Подготовлен план ниже (раздел 4).

### 1.6 Дополнительная защита API / логирование
- Safe logging (без паролей/токенов/cookies/секретов): неудачные admin login, rate limit, CSRF invalid, invalid initData, forbidden admin. Файлы: `backend/app/routers/auth.py`, `backend/app/services/telegram_auth.py`.
- Проверки подтверждены тестами: unauth admin endpoints, CSRF required for cookie unsafe requests, wrong password, rate limit, initData bad/expired/future.
- IDOR по заказам пользователей ранее проверено: выборка по verified `telegram_id`.

## 2. Какие тесты выполнены

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest tests/test_security_phase2.py -q
# 5 passed, 1 warning

.\venv\Scripts\python.exe -m pytest -q
# 82 passed, 2 skipped, 1 warning
```

Новые Phase 2 тесты (`backend/tests/test_security_phase2.py`):
- login устанавливает HttpOnly session cookie и CSRF token;
- `/api/auth/admin/session` сообщает authenticated после login;
- logout отзывает сессию;
- unsafe cookie-auth admin request без CSRF header получает 403;
- wrong password получает 401.

Существующие security tests (Phase 1) также проходят, включая Telegram initData bad/expired/future, default password/dev bypass in production, brute-force 429, admin endpoints auth, security headers, upload bad signature.

## 3. Риски, которые остались

| Риск | Уровень | Статус | Комментарий |
|---|---:|---|---|
| Distributed rate limiting без Redis | MEDIUM | Частично | Fallback in-memory работает только в одном процессе и сбрасывается на рестарте. Для нескольких Render instances нужен `REDIS_URL`. |
| Same-session Telegram initData reuse | LOW/MEDIUM | Принятый компромисс | Жёсткий replay-block сломает Mini App. Есть freshness/auth_date/HMAC проверки. |
| CSP только Report-Only | MEDIUM | Частично | Не enforce. Нужен наблюдение и аккуратный переход на enforce. |
| Admin session в cookie при XSS + CSRF misconfig | MEDIUM | Снижено | HttpOnly cookie защищает token от JS, CSRF header обязателен для unsafe методов, SameSite настроен. Но XSS всё ещё опасен. |
| DDoS/WAF на edge | MEDIUM | Внешняя задача | Приложение не может гарантировать полную защиту. Нужен Render/Cloudflare/WAF. |
| Backup restore не проверен на production-like окружении | MEDIUM | Документировано | Нужна тестовая восстановление на копии БД. |
| Legacy Basic Auth fallback | LOW | Совместимость | Оставлен для API/совместимости; frontend его не использует. В production default password запрещён. |

## 4. PostgreSQL Backup & Recovery Plan

### 4.1 Текущее состояние
- В репозитории есть локальные скрипты: `scripts/backup-db.ps1`, `scripts/restore-db.ps1` (+ `.bat`).
- Они рассчитаны на локальный `.postgres` и пользователя `uytextile_user`.
- Render/production backup нужно настраивать через Render PostgreSQL backups/snapshots или внешний cron/pg_dump в безопасное хранилище.

### 4.2 Рекомендуемый план (production)
- **Частота:** ежедневный автоматический backup минимум 1 раз в сутки; перед релизами/миграциями — ручной snapshot.
- **Retention:** 7 ежедневных, 4 недельных, 3 месячных (адаптировать под тариф/хранилище).
- **Формат:** `pg_dump -Fc` (custom) + опционально plain SQL для критических миграций.
- **Хранение:** отдельное приватное хранилище (S3-compatible/Render backups), доступ только по least privilege. Шифрование at rest и in transit.
- **Секреты:** DATABASE_URL/credentials только в Render env/secret manager, не в git, не в логах.
- **Проверка восстановления:** ежемесячно восстанавливать последний backup в тестовую БД/стенд, запускать smoke tests (логин, каталог, заказы, админка).

### 4.3 Инструкция восстановления (тестовая БД, безопасно)
1. Создать **новую тестовую** PostgreSQL DB (не production).
2. Скачать backup/snapshot в защищённое место.
3. Восстановить:
   ```powershell
   pg_restore --clean --if-exists --no-owner --no-privileges -h <TEST_HOST> -U <TEST_USER> -d <TEST_DB> <backup.dump>
   ```
4. Проверить:
   - таблицы созданы, количество заказов/пользователей соответствует ожиданиям;
   - `/api/health` на тестовом backend = healthy;
   - логин админки, каталог, создание/просмотр заказа на тесте.
5. Зафиксировать дату, результат, время восстановления, ответственного.

### 4.4 Что не делалось
- Production DB не изменялась, не очищалась, не восстанавливалась.
- Автоматический restore на live окружении не запускался.

## 5. Зависимости

Добавлено:
- `redis>=5.0.0` — optional distributed rate limiting backend. Код работает без Redis (fallback in-memory).

Не добавлялось: платная инфраструктура, WAF, внешние SaaS.

## 6. Ручные действия

1. **Render env:** при необходимости задать `REDIS_URL` (если есть managed Redis) для multi-instance rate limiting; оставить пустым, если не используется.
2. **Redis:** если нужен distributed rate limit, создать managed Redis/Upstash/Render Redis по вашему выбору и добавить `REDIS_URL`. Без него лимиты process-local.
3. **CSP Enforce:** после наблюдения Report-Only включить enforce-версию, предварительно проверив Telegram WebApp, push, загрузки изображений, внешние ресурсы.
4. **Backup:** настроить автоматические Render PostgreSQL backups/внешний pg_dump cron, retention, encrypted storage, ежемесячный restore drill на тестовой БД.
5. **Secrets rotation:** при любом подозрении ротировать `BOT_TOKEN`, DB password, `ADMIN_PASSWORD`, VAPID keys. Не хранить в git.
6. **GitHub:** branch protection, secret scanning, Dependabot alerts.

## 7. Итог

- Phase 2 реализовала практический HttpOnly session auth для admin + CSRF, опциональный Redis rate-limit backend, CSP Report-Only, безопасное логирование, backup/recovery план, и дополнительные тесты.
- Все backend тесты зелёные: **82 passed, 2 skipped, 1 warning**.
- Изменения не пушились и не деплоились. Production secrets/DB не изменялись.
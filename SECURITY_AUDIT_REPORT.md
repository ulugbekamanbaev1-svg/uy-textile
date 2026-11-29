# SECURITY_AUDIT_REPORT.md — Uy Textile

Дата аудита: 2026-11-30  
Ветка: `security-hardening` (создана от `main@536b964`, рабочее дерево до аудита было чистым)

## 1. Общее состояние безопасности

**Итог:** базовая архитектура уже имела важные плюсы (Telegram initData HMAC-проверка, admin-защита на роутерах, scoped доступ к заказам пользователя, Pydantic-валидация, UUID-имена загрузок, отсутствие `dangerouslySetInnerHTML`/raw SQL string-formatting). В ходе аудита найдены и частично исправлены практические риски: слабые дефолты/хранение пароля админки в браузере, отсутствие rate-limit на auth/создание заказа, отсутствие security headers, недостаточная защита от brute-force на админ-логине, слабая проверка `auth_date` будущего времени.

**Статус после hardening:** критических подтверждённых дыр «админка открыта без auth» не найдено. Основные HIGH/MEDIUM из области приложения исправлены или снижены. Остаются инфраструктурные/операционные задачи (Render/GitHub/секреты/CSP/распределённый rate limit/WAF), которые нельзя безопасно выполнить автоматически из репозитория.

## 2. Обнаруженные уязвимости и обработка

| ID | Область | Уровень | Находка | Статус | Что сделано / что осталось |
|---|---|---:|---|---|---|
| SEC-01 | Admin/Frontend | HIGH | Пароль админки сохранялся в `localStorage`, в коде был fallback `admin123`, Basic Auth отправлялся по умолчанию | Исправлено | `admin/src/services/adminApi.js`: пароль хранится в `sessionStorage`, legacy `localStorage` мигрируется и очищается; удалён fallback `admin123`; заголовок Authorization добавляется только при наличии пароля. `LoginScreen.jsx`/`App.jsx`/`QrPanel.jsx` обновлены. Остаточный риск: пароль в sessionStorage всё ещё доступен JS при XSS. |
| SEC-02 | Auth/Backend | HIGH | В production дефолтный `ADMIN_PASSWORD=admin123` мог приниматься, `ADMIN_DEV_BYPASS` по умолчанию включён в коде | Исправлено (defense-in-depth) | `backend/app/services/telegram_auth.py`: в production пароль `admin123`/пустой не принимается; dev bypass не разрешается. `backend/app/main.py`: startup warning/error в логах. Ручное действие: задать сильный `ADMIN_PASSWORD` и `ADMIN_DEV_BYPASS=false` в Render. |
| SEC-03 | Auth/API | MEDIUM | Нет rate-limit на `/api/auth/telegram`, нет защиты от brute-force admin auth, нет лимита на создание заказов | Исправлено | `rate_limit.py`: добавлены `admin_auth_limiter`, `telegram_auth_limiter`, `order_create_limiter`. `telegram_auth.py`: лимитируются неудачные попытки admin/telegram auth (успешные запросы не расходуют лимит). `routers/auth.py`: rate limit на `/api/auth/telegram`. `routers/orders.py`: rate limit на создание заказа. Ограничение: лимиты in-memory, не распределённые между инстансами. |
| SEC-04 | Telegram Mini App | MEDIUM | `auth_date` проверялся только на устаревание > 24h; будущий `auth_date` не отклонялся; строгий replay-cache несовместим с same-session initData | Частично исправлено | `telegram_auth.py`: отклоняется `auth_date` в будущем (+60s skew), сохраняется проверка устаревания 24h, HMAC/compare_digest сохранены. Replay одной и той же initData в сессии не блокируется намеренно, иначе сломается Mini App. Рекомендация: для особо чувствительных операций использовать одноразовые server-side nonce/контексты. |
| SEC-05 | Frontend/Backend headers | MEDIUM | Отсутствовали базовые security headers | Исправлено | `backend/app/main.py`: middleware добавляет `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options=SAMEORIGIN`, `Permissions-Policy`, `Cache-Control: no-store` для `/api/*`, `HSTS` в production. `admin/public/_headers`, `frontend/public/_headers`: базовые headers для static сайтов. CSP не включён жёстко, чтобы не сломать Telegram WebApp/встроенные сценарии; нужен аккуратный rollout. |
| SEC-06 | Secrets / Git | HIGH (операционный) | Локальный `backend/.env` содержит реальный `BOT_TOKEN` и local DB URL; файл gitignored, но присутствует на диске | Не исправлялось автоматически | Секреты не выводились. Файл не добавлен в git. Рекомендация: не копировать `.env` в чужие среды, убедиться, что он никогда не публиковался; при любом подозрении на утечку — ротировать BOT_TOKEN/пароли/ключи в Render/Telegram/BotFather. Git history проверена по именам переменных — реальных значений в найденных шаблонах не обнаружено. |
| SEC-07 | Uploads | MEDIUM | Нужна проверка ограничений загрузки | Проверено / уже было | `POST /api/admin/uploads` и broadcast upload: admin-only, размерные лимиты, magic bytes, UUID-имена, без доверия имени файла клиента. Тест добавлен на отклонение неверной сигнатуры файла. |
| SEC-08 | Access Control / IDOR | HIGH | Риск доступа к чужим заказам/админ-функциям | Проверено | Заказы пользователя: `require_telegram_user`, выборка по `telegram_id`. Claim: проверка телефона, 404 при несовпадении/чужом заказе. Admin/notifications/QR/admin analytics: router-level `require_admin`. Публичные endpoints — ожидаемые. |
| SEC-09 | SQLi / Command Injection / Dangerous sinks | CRITICAL potential | Риск SQL/command injection | Не подтверждено | SQLAlchemy ORM; raw `text()` в основном статические/параметризованные. Grep по `text(f`/format/execute patterns и `dangerouslySetInnerHTML/innerHTML/eval/document.write` в src не дал подтверждённых опасных паттернов. |
| SEC-10 | Rate limiting coverage | MEDIUM | Глобальная защита от DDoS/перегрузки на уровне приложения ограничена | Частично | Есть лимиты на auth, order create/read/claim, QR, analytics, currency, notifications. Нет распределённого лимита/WAF/глобального throttling на все endpoints. Нужна инфраструктурная защита Render/Cloudflare/WAF. |
| SEC-11 | Dependencies | MEDIUM | Уязвимые зависимости | Проверено | `pip-audit`: no known vulnerabilities. `npm audit --omit=dev` в `frontend` и `admin`: 0 vulnerabilities. Обновления выполнялись только точечно/не массово. |
| SEC-12 | CORS / CSRF | MEDIUM | CORS и CSRF-настройки | Проверено / улучшено | CORS ограничен env-origin list, credentials enabled только для разрешённых origins, методы сужены до явного списка. Auth использует заголовки (Authorization/X-Telegram-Init-Data), cookies-сессии не используются — классический browser CSRF риск снижен. |

## 3. Изменённые файлы

### Код
- `backend/app/main.py` — security headers middleware, startup warnings, CORS methods hardening.
- `backend/app/services/telegram_auth.py` — auth_date future check, replay-cache helper (non-breaking), admin/telegram auth failure rate limiting, production default-password/dev-bypass defense, backward-compatible `require_admin` signature.
- `backend/app/services/rate_limit.py` — лимитеры для auth и создания заказов.
- `backend/app/routers/auth.py` — rate limit на Telegram auth.
- `backend/app/routers/orders.py` — rate limit на создание заказа.
- `admin/src/services/adminApi.js` — sessionStorage для пароля, миграция/очистка legacy localStorage, удалён fallback `admin123`.
- `admin/src/App.jsx` — sessionStorage auth state/logout cleanup.
- `admin/src/components/LoginScreen.jsx` — sessionStorage, нейтральное сообщение об ошибке пароля.
- `admin/src/components/QrPanel.jsx` — удалён fallback `admin123`.
- `admin/public/_headers` — базовые security headers.
- `frontend/public/_headers` — добавлены базовые security headers.

### Тесты
- `backend/tests/test_security_hardening.py` — новые security tests.

### Отчёт
- `SECURITY_AUDIT_REPORT.md` — этот файл.

## 4. Тесты безопасности

Добавлены/покрыты проверки:
- default admin password `admin123` отклоняется в production;
- dev bypass отклоняется в production;
- Telegram initData: неверная подпись отклоняется;
- Telegram initData: устаревший `auth_date` отклоняется;
- Telegram initData: будущий `auth_date` отклоняется;
- валидный Telegram initData принимается;
- brute-force admin auth получает 429 после лимита;
- защищённые admin/notifications endpoints без auth возвращают 401;
- security headers присутствуют на API-ответе;
- upload с неверной сигнатурой не принимается как успешный;
- endpoints заказов требуют Telegram auth.

## 5. Результаты тестирования

Выполнено:

```powershell
cd backend
.\venv\Scripts\python.exe -m pytest tests/test_security_hardening.py -q
# 11 passed, 1 warning

.\venv\Scripts\python.exe -m pytest -q
# 77 passed, 2 skipped, 1 warning
```

Frontend:

```powershell
cd frontend
node --test tests/visitorTrackerCore.test.mjs
# 10 passed
```

Dependency audit:

```powershell
cd backend
.\venv\Scripts\python.exe -m pip_audit
# No known vulnerabilities found

cd frontend
npm.cmd audit --omit=dev
# found 0 vulnerabilities

cd admin
npm.cmd audit --omit=dev
# found 0 vulnerabilities
```

Статический быстрый поиск:
- опасные HTML sinks (`dangerouslySetInnerHTML`, `innerHTML`, `eval`, `document.write`) в `frontend/src`/`admin/src`: не найдено.
- подозрительные SQL string-exec patterns (`text(f`, `execute(f"..."`, format-%): не найдено.

## 6. Ручные действия в Render / GitHub / секреты

Нельзя выполнить автоматически из репозитория, нужно сделать вручную:

1. **Render backend env**: задать сильный `ADMIN_PASSWORD` (не `admin123`), `ADMIN_DEV_BYPASS=false`, `APP_ENV=production`, корректные `FRONTEND_URL`/`ADMIN_URL`/`CORS_ORIGINS`, `BOT_TOKEN`, при необходимости `VAPID_*`.
2. **Ротация секретов при подозрении утечки**: если `BOT_TOKEN`/DB password/VAPID private key/ADMIN_PASSWORD когда-либо попадали в чат, логи, скриншоты, публичные репозитории или чужие машины — заменить их. Для Telegram bot token: BotFather → revoke/regenerate token → обновить Render env. Для DB: сменить пароль пользователя PostgreSQL в Render, обновить `DATABASE_URL`. Для VAPID: сгенерировать новую пару, обновить env, переподключить устройства.
3. **Render logs**: проверить отсутствие секретов в логах; включить ограничение доступа к dashboard.
4. **GitHub**: убедиться, что репозиторий приватный (если должен быть приватным), проверить GitHub Secret Scanning/Dependabot alerts, защитить `main` branch rules, запретить force-push. Не публиковать `.env`.
5. **WAF/DDoS**: на уровне приложения есть только базовые лимиты; для реальной DDoS-защиты нужен Render/Cloudflare/WAF/rate limiting на edge.
6. **CSP rollout**: перед включением строгого CSP протестировать Telegram WebApp script, PWA, inline styles/Vite assets. Можно начать с Report-Only.
7. **Admin credentials UX**: рассмотреть переход с Basic password в sessionStorage на server-side session/HttpOnly cookie или одноразовый admin login token с коротким TTL. Это потребует аккуратного изменения auth flow.

## 7. Остаточные риски / не полностью закрыто

- **In-memory rate limiting**: сбрасывается при рестарте и не разделяется между инстансами. Для нескольких instances нужен Redis/edge rate limit.
- **Session reuse Telegram initData**: same-session reuse разрешён по совместимости; freshness ограничена 24h.
- **CSP не включён строго**: добавлены другие security headers; CSP требует осторожной настройки под Telegram/Vite.
- **Admin password в sessionStorage**: лучше, чем localStorage+default, но при XSS может быть прочитан. Нужен более сильный session model.
- **Нет централизованного audit log** для всех admin действий (частично есть logs/notifications, но не полный security audit trail).
- **DDoS**: полноценная защита не гарантируется приложением.

## 8. Рекомендации

- Включить Dependabot/GitHub secret scanning и branch protection.
- Добавить edge rate limiting / WAF (Cloudflare/Render).
- Ввести server-side admin sessions (HttpOnly, Secure, SameSite) или короткоживущие токены.
- Добавить CSP Report-Only → CSP Enforce после наблюдения.
- Добавить security audit log (кто/когда/что изменил в админке).
- Добавить периодическую ротацию секретов и runbook инцидентов.
- Ограничить размер/частоту дорогих export/download endpoints и добавить мониторинг.
- Для Telegram Mini App рассмотреть backend-issued short-lived session после проверки initData, чтобы не слать initData на каждый запрос (опционально, с осторожной миграцией).

## 9. Итоговая таблица

| Область | Статус | Результат |
|---|---|---|
| Frontend | Проверено | Убраны опасные default admin password fallback; добавлены static security headers; XSS sinks в src не обнаружены. Остаточный риск: sessionStorage пароль при XSS. |
| Admin Panel | Проверено | Admin endpoints защищены `require_admin`; brute-force ограничен; пароль не хранится в localStorage; default 123 отклоняется в production. Нужен более сильный session model. |
| Backend | Проверено | Добавлены rate limits, security headers, startup warnings, auth hardening. Полная DDoS/WAF защита — инфраструктурная задача. |
| PostgreSQL | Проверено | SQLAlchemy ORM/параметризованные запросы, destructive actions не выполнялись. Публичного DB доступа из frontend нет. Нужен контроль Render DB access/backup policy. |
| Telegram Mini App | Проверено | HMAC, auth_date freshness/future check, проверка user из initData. Same-session reuse разрешён для совместимости. |
| Authentication | Проверено | Admin/Telegram auth hardened; failure rate limits; dev bypass blocked in production. |
| API | Проверено | Ключевые endpoints имеют auth/rate limits/validation. Глобальный distributed throttling не реализован. |
| File Uploads | Проверено | Admin-only, magic bytes, size limits, UUID filenames. Опасные типы не принимаются тестом. |
| Push Notifications | Проверено | Admin-only router, rate limits, device scoped to admin profile, VAPID private key не отдаётся API, payload без PII клиента. |
| Render | Требует ручной проверки/действий | Нужны env hardening, secret rotation при необходимости, log review, WAF/edge protection. Из репозитория не менялось. |
| GitHub | Требует ручной проверки/действий | .env в gitignore; git history по именам секретов не показала реальных значений в шаблонах. Нужны branch protection/secret scanning/Dependabot. |
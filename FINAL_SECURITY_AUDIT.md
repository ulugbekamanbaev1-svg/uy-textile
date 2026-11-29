# FINAL_SECURITY_AUDIT.md — Uy Textile

Дата: 2026-11-30  
Ветка: `security-hardening`  
HEAD: `94371d3 security: allow csrf header in cors and add redis fallback tests`  
База сравнения: `main..HEAD` (23 files, +1457/-153)

## Вердикт

**READY WITH WARNINGS**

Кодовые проверки и автоматические тесты/сборки пройдены, критические кодовые уязвимости, найденные в ходе аудита, исправлены или подтверждены как закрытые. Однако безопасная публикация требует ручной проверки/настройки Render/GitHub/backup/Redis и учёта инфраструктурных ограничений. Я не подтверждаю production-конфигурацию, потому что не имею доступа к Render/GitHub/production DB/secrets.

---

## 1. Область аудита и ограничения

- Работал только в ветке `security-hardening`. `git status` чистый после коммитов.
- Не выполнял push, merge, deploy. Не менял production DB и production secrets. Не выполнял destructive-действия.
- Не было доступа к Render dashboard/env, GitHub settings, production PostgreSQL, реальным устройствам для Web Push/PWA/closed-admin MP3.
- Локальный PostgreSQL (`.postgres`) в момент аудита не был запущен (`pg_ctl status` = server not running), backup-ов в `backups/` не найдено. Реальный restore-тест на отдельной тестовой БД не выполнен; см. раздел 7.

## 2. Выполненные проверки

| Область | Проверка | Результат | Evidence |
|---|---|---|---|
| Git/секреты | Ветка, status, diff vs main, отсутствие tracked `.env`, grep по secret patterns | OK | `security-hardening`, clean; `backend/.env` не tracked; `git grep` по private key/BOT_TOKEN patterns в tracked non-md files показал только кодовые ссылки/env names |
| Admin auth | Session cookie, Basic fallback, Telegram initData, dev bypass in prod, default password in prod | OK | `backend/app/services/telegram_auth.py`, `backend/app/routers/auth.py`, tests in `test_security_hardening.py`, `test_security_phase2.py` |
| HttpOnly sessions | HttpOnly session cookie, expiry, revoke, session endpoint, logout | OK | `backend/app/services/admin_session.py`, `backend/app/models/admin_session.py`, Phase 2 tests |
| CSRF | Unsafe cookie-auth requires `X-CSRF-Token` header; cookie fallback не принимается; CORS allows header | OK/FIXED | `admin_session.py` принимает только header; `main.py` CORS `allow_headers` добавлен `X-CSRF-Token`; `test_security_phase2.py::test_cors_preflight_allows_csrf_header` |
| Telegram Mini App auth | initData HMAC/compare_digest, expiry 24h, future auth_date rejected, admin binding by Telegram ID | OK | `backend/app/services/telegram_auth.py`, tests `test_telegram_init_data_*` |
| Admin API permissions | Все admin routers/notification admin endpoints имеют `Depends(require_admin)`; uploads protected | OK | grep по routers: `admin*`, `notifications`, `qr.admin_router` |
| IDOR / чужие заказы | Пользовательские order endpoints используют verified Telegram identity и фильтруют по `telegram_id`; claim проверяет owner/empty telegram_id | OK | `backend/app/routers/orders.py` (`/my`, `/track`, `/claim`, `POST /orders`) |
| SQL Injection | ORM/parameterized queries; `text()` в main — статические миграции без user input | OK (code review) | `backend/app/main.py`, routers/services |
| XSS | Нет `dangerouslySetInnerHTML`/`innerHTML`/`eval` в `frontend/src`, `admin/src` | OK | `git grep` |
| CORS | Явный `allow_origins=settings.cors_origins_list`, `allow_credentials=True`, ограниченные methods/headers; нет wildcard с credentials | OK/FIXED | `backend/app/main.py`, `backend/app/config.py` |
| Security headers | nosniff, referrer-policy, SAMEORIGIN, permissions-policy, cache-control no-store for API, HSTS in production | OK | `main.py` middleware |
| CSP | Report-Only на frontend/admin `_headers` | PARTIAL | `frontend/public/_headers`, `admin/public/_headers`; backend API CSP не выставляет |
| Rate limiting | Auth/order/qr/analytics limiters; admin auth 429 after failures | OK | `backend/app/services/rate_limit.py`, `test_security_hardening.py` |
| Redis fallback | Без `REDIS_URL`/без redis package/unavailable redis/runtime redis error -> in-memory fallback, без crash | OK with warning | `rate_limit.py`, `test_security_phase2.py` fallback tests |
| Push notifications | Admin-protected endpoints, VAPID private key не в routers/schemas responses, dedupe/retry logic exists | OK (code review) | `notifications.py`, `push_notifications.py`, prior notification tests pass |
| File uploads | Magic-bytes validation, size limit, UUID filename, admin-only endpoint | OK | `backend/app/routers/admin.py` upload endpoint |
| Env/secrets | `.env` gitignored/not tracked; default password/dev bypass blocked in production logic; startup warnings/errors | OK | `.gitignore`, `main.py`, `telegram_auth.py`, config |
| Backup scripts | Статический review `backup-db.ps1`/`restore-db.ps1` | PARTIAL | scripts local-only; restore test not executed |
| Dependency audit | Python deps, frontend/admin prod deps | OK | `pip_audit`: no known vulns; `npm audit --omit=dev`: 0/0 |

## 3. Найденные проблемы и исправления

| Severity | Проблема | Статус | Исправление / Evidence |
|---:|---|---|---|
| MEDIUM | CORS preflight не разрешал `X-CSRF-Token`, из-за чего cross-origin admin session cookie + CSRF мог ломать unsafe запросы | FIXED | `backend/app/main.py`: добавлен `X-CSRF-Token` в `allow_headers`. Тест: `test_security_phase2.py::test_cors_preflight_allows_csrf_header` |
| MEDIUM | Недостаточно явного автоматического покрытия поведения rate limiter при недоступном Redis/runtime Redis ошибке | FIXED | Добавлены тесты в `backend/tests/test_security_phase2.py`: no-Redis fallback, unavailable Redis at init, runtime Redis error fallback to memory |
| LOW | Phase 2 ранее: CSRF cookie fallback мог приниматься как токен | FIXED (Phase 2, подтверждено) | `admin_session.py` принимает CSRF только из header; Phase 2 tests pass |
| INFO | Admin SPA больше не хранит пароль в localStorage/sessionStorage; старые browser sessions потребуют повторный login | ACCEPTED | `admin/src/services/adminApi.js`, `LoginScreen.jsx`, `App.jsx` |

## 4. Остаточные риски / некритичные замечания

| Risk | Severity | Почему осталось | Рекомендация |
|---|---:|---|---|
| Render/GitHub production settings не проверены | HIGH (operational) | Нет доступа к Render/GitHub | Проверить env, HTTPS, CORS, Redis, backups, branch protection, secret scanning, Dependabot вручную до deploy |
| Distributed rate limiting без Redis | MEDIUM | Без `REDIS_URL`/redis package/available Redis лимиты process-local и сбрасываются при restart | Настроить managed Redis и `REDIS_URL`; мониторить логи fallback |
| Redis unavailable fallback может создать ложное ощущение защиты | MEDIUM | Код intentionally деградирует в in-memory, чтобы не ломать сервис | Задокументировать в ops runbook; алертить на warning logs; не считать fallback distributed protection |
| CSP Report-Only | MEDIUM | Не enforce; возможны XSS residual risks | Наблюдать нарушения, затем включить enforce с проверкой Telegram WebApp/PWA/push/images |
| Backup restore не протестирован на отдельной test DB | MEDIUM | Локальный Postgres не запущен, нет локальных backup файлов; production restore запрещён | Выполнить restore drill на изолированной тестовой БД (staging/copy), проверить `/api/health`, login, orders, catalog, admin |
| Backup scripts локальные и не production-grade для Render | MEDIUM | `scripts/backup-db.ps1|restore-db.ps1` ориентированы на `.postgres` локально | Использовать Render PostgreSQL backups/snapshots или внешний pg_dump cron в encrypted storage |
| Telegram initData reuse внутри срока жизни | LOW/MEDIUM | Жёсткий replay-block может сломать Mini App; freshness ограничена auth_date | Принятый компромисс; при необходимости добавить server-side nonce/jti с аккуратной совместимостью |
| Legacy Basic Auth fallback | LOW | Оставлен для совместимости/scripts | Ограничить использованием только в controlled contexts; в production требовать strong `ADMIN_PASSWORD` |
| Custom MP3 при полностью закрытой админке | LOW (platform) | Браузер/PWA ограничение | Документировано в notification setup; использовать Web Push |
| Real-device Web Push/PWA behaviour | LOW/MEDIUM | Не проверено на реальных устройствах | Провести manual smoke на Android/desktop/browser PWA install scenarios |
| DDoS/WAF/edge protection | MEDIUM | Вне scope приложения | Настроить Render/Cloudflare/WAF/rate limits at edge |

## 5. Совместимость (code-level checks)

| Сценарий | Статус | Evidence / Note |
|---|---|---|
| Admin login | PASS | `/api/auth/admin/login` sets HttpOnly session + CSRF; tests pass |
| Admin logout | PASS | `/api/auth/admin/logout` revokes session, clears cookies; test pass |
| Session persists after refresh | PASS (code/test) | `/api/auth/admin/session` reads cookie session; frontend checks on load |
| Session expiry | PASS (code) | `expires_at` checked in session lookup; TTL config `ADMIN_SESSION_TTL_HOURS` |
| CSRF on data changes | PASS | `require_admin` rejects unsafe cookie-auth without `X-CSRF-Token`; test pass |
| Telegram Mini App auth/admin | PASS (code) | initData header accepted by `require_admin` and `/api/auth/admin/session`; no CSRF required for header auth |
| QR codes | PASS (existing tests) | `backend/tests/test_qr.py` included in full suite: passed |
| Order creation/status change | PASS (existing tests) | order/notification tests passed; routes protected/scoped |
| Catalog/products/cart/referral | PASS (build/tests) | frontend/admin builds pass; backend suite passes |
| Push notifications | PASS (automated), PARTIAL (real device) | notification tests pass; real-device PWA behavior not verified |
| PWA | PARTIAL | manifests/SW present and build OK; no real-device install/push/closed-admin test |

## 6. Redis / Rate Limiting

| Сценарий | Результат | Evidence |
|---|---|---|
| Without `REDIS_URL` | PASS (fallback) | `test_rate_limit_fallback_without_redis_url` |
| Redis unavailable at init | PASS (fallback, warning logged) | `test_rate_limit_fallback_when_redis_unavailable` |
| Redis runtime error | PASS (fallback to memory) | `test_rate_limit_runtime_redis_error_falls_back_to_memory` |
| With working Redis | NOT VERIFIED live | Redis package not installed in local venv and no Redis instance provisioned/connected in audit env; code path exists |
| After backend restart | EXPECTED: in-memory resets; Redis counters TTL-based | Code review; no live Redis restart test possible here |

**Важно:** fallback не даёт распределённой защиты. При нескольких инстансах Render без общего Redis лимиты будут per-process.

## 7. Backup & Recovery

| Item | Результат |
|---|---|
| `scripts/backup-db.ps1` | Reviewed. Local `.postgres`-oriented backup to `backups/uytextile_*.dump` using `pg_dump -Fc`. |
| `scripts/restore-db.ps1` | Reviewed. Local `.postgres`-oriented restore; stops local pg, restores latest dump into local `uytextile` DB, starts pg. **Not safe to run as-is against a live local dev DB without isolation.** |
| Test restore on separate test DB | NOT EXECUTED | Local Postgres server not running; no isolated test DB provisioned. Starting local DB/changing DBs could be disruptive. No production connection attempted. |

**Manual restore drill required (test/staging DB only):**
1. Create isolated test PostgreSQL DB.
2. `pg_dump -Fc` from source/staging or use latest backup artifact.
3. `pg_restore --clean --if-exists --no-owner --no-privileges -d <TEST_DB> <backup.dump>`.
4. Smoke test: `/api/health`, admin login/session, catalog, create/read order, notifications settings, admin panels.
5. Record RPO/RTO, backup date, result, operator.

## 8. Render / GitHub manual checklist (UNVERIFIED)

### Render
- [ ] `APP_ENV=production`.
- [ ] `ADMIN_DEV_BYPASS=false` (and confirm startup logs show no dev bypass).
- [ ] Strong `ADMIN_PASSWORD` set; not default/empty.
- [ ] `BOT_TOKEN` configured; webhook/Telegram settings correct.
- [ ] `CORS_ORIGINS` contains only trusted frontend/admin origins (HTTPS).
- [ ] `PUBLIC_API_URL`/`WEBAPP_URL` correct HTTPS values.
- [ ] `REDIS_URL` configured if multi-instance/distributed rate limiting required; otherwise accept per-process limit.
- [ ] PostgreSQL backups enabled; retention policy configured; restore drill scheduled.
- [ ] HTTPS enforced; HSTS active at edge (app sets header in production).
- [ ] Logs/alerts monitored for `security.*` warnings, rate-limit fallback, auth failures.
- [ ] VAPID keys configured/managed securely; private key not exposed.
- [ ] No secrets in Render build logs or repo.

### GitHub
- [ ] Branch protection on `main` (PR required, reviews, status checks).
- [ ] Secret scanning enabled; push protection enabled.
- [ ] Dependabot alerts and security updates enabled.
- [ ] Actions/workflows reviewed for secret exposure.
- [ ] Rotate any secrets if exposure suspected (BOT token, DB, ADMIN_PASSWORD, VAPID).

## 9. Tests / Builds / Audits

| Command | Result |
|---|---|
| `cd backend; .\venv\Scripts\python.exe -m pytest -q` | **PASS** — 86 passed, 2 skipped, 1 warning |
| `cd frontend; node --test tests/visitorTrackerCore.test.mjs` | **PASS** — 10 passed, 0 failed |
| `cd admin; npm.cmd run build` | **PASS** — built (chunk-size warning) |
| `cd frontend; npm.cmd run build` | **PASS** — built (chunk-size warning) |
| `cd backend; .\venv\Scripts\python.exe -m pip_audit` | **PASS** — No known vulnerabilities found |
| `cd frontend; npm.cmd audit --omit=dev` | **PASS** — 0 vulnerabilities |
| `cd admin; npm.cmd audit --omit=dev` | **PASS** — 0 vulnerabilities |
| Admin automated tests | **N/A** — no `test` script in `admin/package.json` |

Warning notes: pytest reports existing Starlette `httpx`/testclient deprecation warning; Vite reports large chunk size warnings. These are non-blocking but should be tracked.

## 10. Git / Release readiness

- Branch: `security-hardening`.
- Status: clean.
- Commits on top of `main`: `92684ca`, `e6e2f6f`, `94371d3` (security hardening) plus prior notification commit already on main history as appropriate.
- No push/merge performed.
- No production secrets committed; `.env` ignored and untracked.
- Compatibility: changes are backward-compatible for API clients where possible (Basic Auth fallback retained; Telegram initData flow retained). Admin browser users will need to log in again due to session migration.

## 11. Final verdict

**READY WITH WARNINGS**

Можно переходить к публикации только после выполнения ручных Render/GitHub/backup/Redis проверок и принятия документированных ограничений. Не рекомендую ставить READY FOR DEPLOY без подтверждения: production env/CORS/HTTPS/Redis/backups, GitHub protections, и реального restore drill на изолированной тестовой БД.
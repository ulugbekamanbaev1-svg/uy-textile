# Уведомления о заказах: звук, Web Push и PWA

Полная инструкция по системе «Уведомления и звук» для Uy Textile:
10 локальных мелодий, настройки в админке, Web Push на Android/Windows,
несколько устройств, автоматические события по заказам, журнал доставки и
честные ограничения платформы.

Система встроена в существующие backend (FastAPI), frontend (React),
админку (React) и PostgreSQL. Отдельного сервиса, второй базы или платных
подписок не требуется.

---

## 1. Что умеет система

- **10 разных мелодий** (MP3, 3–7 секунд), сгенерированы локально и лежат в
  репозитории. Их можно прослушать и выбрать в админке.
- **Громкость 0–100 %**, повтор сигнала 1–5 раз и интервал повтора 5–120 сек.
- **Главный выключатель** уведомлений и отдельный выключатель звука.
- **События**: новый заказ, отмена заказа, смена статуса заказа.
- **Web Push** через Service Worker + Push API + VAPID. Работает, когда
  админка закрыта (при включённых фоновых процессах браузера/ОС).
- **Несколько устройств**: Android-телефон, Windows-ноутбук и т. д.
  У каждого устройства имя, тип, дата регистрации, статус, последнее
  использование; можно отключить или удалить.
- **Тестовое уведомление** и **журнал доставки**.
- **PWA**: админку можно установить на Android и Windows как приложение.
- Автоматические уведомления отправляются **только после успешного commit**
  заказа и **никогда не ломают checkout**: все ошибки Push проглатываются.
- Повторные доставки **идемпотентны** (dedupe по ключу), временные ошибки
  повторяются до 3 раз.

### Список мелодий

| № | ID | Название | Файл | Длительность |
| --- | --- | --- | --- | --- |
| 1 | `classic_bell` | Classic Bell | `01-classic-bell.mp3` | ~4.4 с |
| 2 | `cash_register` | Cash Register | `02-cash-register.mp3` | ~3.2 с |
| 3 | `digital_alert` | Digital Alert | `03-digital-alert.mp3` | ~3.0 с |
| 4 | `soft_piano` | Soft Piano | `04-soft-piano.mp3` | ~6.0 с |
| 5 | `corporate_notification` | Corporate Notification | `05-corporate-notification.mp3` | ~4.0 с |
| 6 | `modern_pop` | Modern Pop | `06-modern-pop.mp3` | ~5.0 с |
| 7 | `uzbek_melody` | Uzbek Melody | `07-uzbek-melody.mp3` | ~7.0 с |
| 8 | `notification_pro` | Notification Pro | `08-notification-pro.mp3` | ~3.0 с |
| 9 | `marimba` | Marimba | `09-marimba.mp3` | ~5.0 с |
| 10 | `grand_chime` | Grand Chime | `10-grand-chime.mp3` | ~6.0 с |

Файлы лежат в `backend/app/static/sounds/` и отдаются backend по адресу
`https://<backend>/static/sounds/<file>.mp3`. Мелодии разные: совпадающие по
размеру файлы имеют разные хеши.

Перегенерировать мелодии (необязательно):

```powershell
cd C:\Users\DELL\Desktop\uy-textile
backend\venv\Scripts\python.exe backend\scripts\generate_notification_sounds.py
```

Скрипт использует только стандартную библиотеку Python и `lameenc` для
кодирования MP3. Готовые MP3 уже закоммичены, поэтому на Render ничего
генерировать не нужно.

---

## 2. Как это работает (важно понимать ограничения)

Есть два независимых канала:

1. **Системное Web Push-уведомление** — его показывает Service Worker через
   `registration.showNotification()`. Оно приходит, даже когда вкладка/админка
   закрыта, если браузер/ОС разрешает фоновые Push. Звук в этом режиме —
   **системный звук уведомления** (если он включён в настройках ОС).
2. **Выбранная MP3-мелодия** — играется через `HTMLAudioElement` на открытой
   странице админки (в том числе в фоне) или в установленной PWA.

Честное ограничение: **браузер не даёт Service Worker произвольно проигрывать
MP3 при полностью закрытом приложении**. Поэтому:

- админка открыта / установлена как PWA и работает в фоне → играет выбранная
  мелодия;
- админка полностью закрыта → приходит системное уведомление со системным
  звуком ОС, выбранная MP3 не играет.

Это ограничение платформы (Chrome/Edge/Android), а не бага приложения. Оно
явно показано в админке в блоке «Ограничение платформы».

---

## 3. Таблицы PostgreSQL

При старте backend (`app/main.py`, lifespan) выполняет
`Base.metadata.create_all` и безопасные `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
+ `CREATE INDEX IF NOT EXISTS`. Alembic не используется. Данные не удаляются.

### `notification_settings`

Одна строка на магазин (`admin_id = 0`). Все входы в админку (пароль или
Telegram) видят одни и те же настройки.

| Колонка | Тип | Назначение |
| --- | --- | --- |
| `id` | INTEGER PK | |
| `admin_id` | INTEGER UNIQUE | канонический владелец, `0` |
| `enabled` | BOOLEAN | главный выключатель |
| `sound_enabled` | BOOLEAN | звук вкл/выкл |
| `selected_sound` | VARCHAR(40) | ID мелодии |
| `volume` | INTEGER | 0–100 |
| `notify_new_orders` | BOOLEAN | новый заказ |
| `notify_cancelled_orders` | BOOLEAN | отмена |
| `notify_status_changes` | BOOLEAN | смена статуса |
| `repeat_signal` | INTEGER | 1–5 |
| `repeat_interval_seconds` | INTEGER | 5–120 |
| `vapid_public_key` | TEXT | публичный VAPID |
| `vapid_private_key` | TEXT | приватный VAPID (**никогда не отдаётся API**) |
| `created_at` / `updated_at` | TIMESTAMPTZ | |

### `push_devices`

| Колонка | Тип | Назначение |
| --- | --- | --- |
| `id` | INTEGER PK | |
| `admin_id` | INTEGER | владелец, `0` |
| `device_name` | VARCHAR(120) | имя устройства |
| `device_type` | VARCHAR(20) | android / ios / windows / mac / linux / other |
| `endpoint` | VARCHAR(600) UNIQUE | Push endpoint |
| `p256dh`, `auth` | VARCHAR | ключи подписки |
| `is_active` | BOOLEAN | включено/отключено |
| `user_agent` | VARCHAR(400) | |
| `failed_count`, `last_error` | | диагностика |
| `created_at`, `last_used_at`, `updated_at` | TIMESTAMPTZ | |

Подписка уникальна по `endpoint`: повторная регистрация того же устройства
обновляет запись, а не создаёт дубль.

### `notification_logs`

| Колонка | Тип | Назначение |
| --- | --- | --- |
| `id` | INTEGER PK | |
| `admin_id` | INTEGER | |
| `order_id` | INTEGER NULL | связь с заказом |
| `notification_type` | VARCHAR(40) | order_created / order_cancelled / order_status / test / manual |
| `title`, `message` | | текст |
| `delivery_status` | VARCHAR(20) | pending / sent / partial / failed / no_devices / skipped |
| `sent_count`, `failed_count`, `attempts` | INTEGER | статистика |
| `payload` | TEXT | JSON для повторной отправки |
| `last_error` | TEXT | последняя ошибка |
| `dedupe_key` | VARCHAR(160) UNIQUE | идемпотентность |
| `created_at`, `updated_at`, `next_retry_at` | TIMESTAMPTZ | |

Индексы: `dedupe_key` (unique), `endpoint` (unique), `admin_id`, `order_id`,
`delivery_status`, `created_at`.

---

## 4. Переменные окружения

Добавьте в Render → backend → Environment. Полный список также есть в
`backend/.env.example`.

| Переменная | Обязательна | Значение по умолчанию | Назначение |
| --- | --- | --- | --- |
| `VAPID_PUBLIC_KEY` | нет | пусто | публичный ключ Web Push |
| `VAPID_PRIVATE_KEY` | нет | пусто | приватный ключ Web Push |
| `VAPID_SUBJECT` | нет | `mailto:admin@uytextile.uz` | контакт для Push-сервисов |
| `NOTIFICATION_MAX_ATTEMPTS` | нет | `3` | попыток доставки |
| `NOTIFICATION_RETRY_SECONDS` | нет | `60` | период retry-воркера |
| `NOTIFICATION_REPEAT_SIGNAL` | нет | `1` | повтор по умолчанию |
| `NOTIFICATION_REPEAT_INTERVAL_SECONDS` | нет | `15` | интервал повтора по умолчанию |

Если `VAPID_PUBLIC_KEY` и `VAPID_PRIVATE_KEY` **не заданы**, backend один раз
генерирует пару и сохраняет её в `notification_settings` в PostgreSQL. Приватный
ключ никогда не возвращается ни одним API. Если заданы оба — используются они
(приоритет у Render env).

> Не коммитьте реальные VAPID-ключи в репозиторий. В репозитории только
> `.env.example` с пустыми значениями.

### Сгенерировать VAPID-пару для Render

```powershell
cd C:\Users\DELL\Desktop\uy-textile
backend\venv\Scripts\python.exe backend\scripts\generate_vapid_keys.py
```

Скрипт напечатает:

```
VAPID_PUBLIC_KEY=...
VAPID_PRIVATE_KEY=...
VAPID_SUBJECT=mailto:admin@uytextile.uz
```

Скопируйте значения в Render. Приватный ключ — это base64url от 32-байтового
скаляра P-256; `pywebpush`/`py_vapid` принимают его напрямую. Можно также
использовать PEM — backend понимает оба формата.

> Смена VAPID-ключей инвалидирует старые подписки. После смены откройте админку
> на каждом устройстве и нажмите «Обновить подписку» (клиент сам отпишется от
> старого ключа и создаст новую подписку).

---

## 5. API (все под admin-авторизацией)

Все маршруты требуют `require_admin` (Basic `ADMIN_PASSWORD` или Telegram
`initData`). Префикс: `/api/notifications`.

| Метод | Путь | Назначение |
| --- | --- | --- |
| GET | `/settings` | настройки + каталог мелодий + публичный VAPID |
| PUT | `/settings` | сохранить настройки |
| GET | `/vapid-public-key` | публичный VAPID |
| GET | `/sounds` | каталог мелодий |
| GET | `/devices` | список устройств |
| POST | `/subscribe` | зарегистрировать/обновить устройство |
| DELETE | `/devices/{id}` | удалить устройство |
| POST | `/devices/{id}/disable` | отключить |
| POST | `/devices/{id}/enable` | включить |
| POST | `/test` | тестовое уведомление |
| POST | `/send` | ручное уведомление |
| GET | `/logs` | журнал доставки (limit 1–200) |
| POST | `/events/order-created` | событие «новый заказ» |
| POST | `/events/order-cancelled` | событие «отмена» |
| POST | `/events/order-status` | событие «смена статуса» |

Ограничения частоты (in-memory, по хешу IP, IP не сохраняется):

- `/test` — 5 запросов/мин;
- `/send` и `/events/*` — 20/мин;
- `/subscribe` — 30/мин.

Валидация: endpoint только `https://`, ключи `p256dh`/`auth` обязательны,
volume 0–100, repeat 1–5, интервал 5–120, статус только из
`new|confirmed|delivering|done|cancelled`. Push-payload не содержит телефона,
адреса и имени клиента — только номер заказа, сумму и количество позиций.

### Автоматические события

- `POST /api/orders` → после `commit` → `notify_order_created(order.id)`.
- `PATCH /api/admin/orders/{id}/status` → после `commit`:
  - `cancelled` → `notify_order_cancelled`;
  - любой другой новый статус → `notify_order_status_changed`.
- Ключи дедупликации: `order_created:{id}`, `order_cancelled:{id}`,
  `order_status:{id}:{status}`. Повторный вызов возвращает `duplicate: true` и
  не отправляет второй Push.

---

## 6. Админка: раздел «Уведомления и звук»

Меню слева → **Уведомления и звук**.

Что есть в разделе:

1. **Статусы**: включены ли уведомления, выдано ли разрешение, настроен ли
   VAPID (Render env или PostgreSQL), поддерживает ли браузер Push.
2. **Звук и мелодия**:
   - главный выключатель;
   - выключатель звука;
   - громкость 0–100 % (ползунок, по отпусканию играет превью);
   - 10 карточек мелодий: клик выбирает и проигрывает, кнопка ▶ — превью;
   - повтор 1–5 раз и интервал 5–120 сек;
   - переключатели «Новые заказы», «Отмена заказа», «Изменение статуса»;
   - кнопка **Тестовое уведомление**.
3. **Мои устройства**: имя, тип, дата регистрации, статус, последнее
   использование, ошибка; кнопки «Отключить/Включить» и «Удалить».
   Кнопка «Подключить это устройство» запрашивает разрешение и создаёт Push-
   подписку.
4. **Журнал доставки**: последние попытки, статус, счётчики, ошибки.
5. **Ограничение платформы** — честное пояснение про MP3 при закрытом
   приложении.

Настройки сохраняются автоматически (debounce 500 мс), статус сохранения
показан рядом с заголовком.

---

## 7. PWA: установка на Android и Windows

Админка — отдельное PWA (`admin/public/manifest.webmanifest`,
`admin/public/sw.js`). Витрина имеет свой Service Worker; они не конфликтуют,
потому что это разные сайты/области.

### Android (Chrome)

1. Откройте админку по HTTPS: `https://<admin>.onrender.com`.
2. Войдите в админку.
3. Меню Chrome (⋮) → **Установить приложение** / **Добавить на главный экран**.
4. Откройте установленную PWA.
5. Раздел «Уведомления и звук» → **Подключить это устройство** →
   разрешите уведомления.
6. Отключите агрессивную экономию батареи для Chrome/приложения
   (Настройки Android → Приложения → Chrome → Батарея → «Без ограничений»),
   иначе Push может задерживаться в Doze.

### Windows (Chrome / Edge)

1. Откройте админку по HTTPS.
2. Chrome: значок установки в адресной строке → **Установить**.
   Edge: ⋯ → Приложения → **Установить этот сайт как приложение**.
3. Откройте установленное приложение.
4. «Уведомления и звук» → **Подключить это устройство** → разрешите.
5. В Windows: Параметры → Система → Уведомления → включите уведомления для
   Chrome/Edge и нужного приложения.
6. Чтобы Push приходил при закрытом браузере:
   - Chrome: `chrome://settings/system` → включите
     **«Продолжать работу фоновых приложений после закрытия Chrome»**;
   - Edge: `edge://settings/system` → аналогичная настройка.

### iPhone / iPad (опционально)

iOS 16.4+ поддерживает Web Push для PWA, добавленных на экран «Домой»
(Safari → Поделиться → «На экран Домой»). На обычной вкладке Safari Push
не работает — это ограничение Apple.

---

## 8. Локальная проверка

Web Push требует **secure context**: HTTPS или `localhost`. На `localhost`
всё работает без сертификата.

1. Запустите backend:

   ```powershell
   cd C:\Users\DELL\Desktop\uy-textile\backend
   .\venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

   При старте создаются таблицы и, если VAPID не задан, генерируется пара.

2. Запустите админку:

   ```powershell
   cd C:\Users\DELL\Desktop\uy-textile\admin
   npm run dev
   ```

3. Откройте `http://localhost:5174`, войдите в админку.
4. «Уведомления и звук» → «Подключить это устройство».
5. Проверьте 10 мелодий кнопкой ▶ и «Тестовое уведомление».
6. Сделайте реальный заказ на витрине (`http://localhost:5173`) и убедитесь,
   что пришёл Push и заиграла выбранная мелодия.
7. Поменяйте статус заказа в админке на `cancelled` — должно прийти
   уведомление об отмене; повторная отмена не создаёт дубль.

### Быстрая проверка backend без браузера

```powershell
# без пароля (APP_ENV=development, ADMIN_DEV_BYPASS=true)
curl.exe -u admin:admin123 http://localhost:8000/api/notifications/settings
curl.exe -u admin:admin123 http://localhost:8000/api/notifications/sounds
curl.exe -u admin:admin123 -X POST http://localhost:8000/api/notifications/test
```

Проверка, что мелодия отдаётся:

```powershell
curl.exe -I http://localhost:8000/static/sounds/01-classic-bell.mp3
```

---

## 9. Деплой на Render

### 9.1 Backend

1. Environment → добавьте `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`,
   `VAPID_SUBJECT` (см. раздел 4). Либо оставьте пустыми — ключи создадутся
   в PostgreSQL автоматически.
2. Убедитесь, что `requirements.txt` содержит `pywebpush` (уже добавлен).
3. Deploy. При старте:
   - создаются таблицы `notification_settings`, `push_devices`,
     `notification_logs`;
   - добавляются индексы и колонки (`IF NOT EXISTS`);
   - запускается retry-воркер (каждые 60 сек).
4. Проверьте `https://<backend>/api/health` → `healthy`.

### 9.2 Admin (Static Site)

1. Build Command: `npm ci && npm run build`, Publish Directory: `dist`.
2. Deploy. Убедитесь, что в `dist` попали `sw.js`, `manifest.webmanifest`,
   иконки и `_headers` (они лежат в `admin/public`).
3. **Важно:** на Render статические файлы должны отдаваться раньше SPA-
   catch-all. В `admin/public/_redirects` есть правило `/* /index.html 200`,
   а `_headers` задаёт `Cache-Control: no-cache` для `sw.js`. Проверьте после
   деплоя:

   ```powershell
   curl.exe -I https://<admin>.onrender.com/sw.js
   curl.exe -I https://<admin>.onrender.com/manifest.webmanifest
   curl.exe -I https://<admin>.onrender.com/icon-192.png
   ```

   Ожидаемо: `200`, `Content-Type: application/javascript` для `sw.js` и
   `application/manifest+json` для манифеста. Если вместо файла приходит
   `index.html` — правило catch-all перехватывает запрос; удалите/поправьте
   `_redirects` так, чтобы `/sw.js` и `/manifest.webmanifest` не переписывались
   (например, оставьте catch-all только для навигационных запросов или
   используйте `_headers`/настройки Render).

4. Откройте админку, войдите, подключите устройство.

### 9.3 Frontend

Витрину пересобирать не обязательно для Push, но если менялись общие файлы —
сделайте обычный deploy.

---

## 10. Проверка после деплоя (чек-лист)

- [ ] `GET /api/notifications/settings` с паролем возвращает 10 мелодий и
      `vapid_configured: true`.
- [ ] `GET /static/sounds/01-classic-bell.mp3` отдаёт `audio/mpeg`, не HTML.
- [ ] В админке все 10 мелодий играют по кнопке ▶.
- [ ] Ползунок громкости меняет громкость превью.
- [ ] «Тестовое уведомление» приходит на подключённый телефон и ноутбук.
- [ ] Реальный заказ с витрины → Push приходит один раз.
- [ ] Повторная отправка того же события → `duplicate: true`, второго Push нет.
- [ ] Отмена заказа → уведомление об отмене.
- [ ] Смена статуса → уведомление о статусе.
- [ ] Выключение главного тумблера → автоматические Push не приходят
      (в журнале `skipped`).
- [ ] Отключение устройства → Push на него не приходит.
- [ ] Удаление устройства → запись исчезает из списка.
- [ ] Без авторизации `GET /api/notifications/settings` → `401`.
- [ ] Закрытая админка (браузер работает в фоне) → приходит системное
      уведомление; при открытой админке играет выбранная MP3.
- [ ] `https://<admin>/sw.js` отдаётся как JS, не как `index.html`.

---

## 11. Автоматические тесты

```powershell
cd C:\Users\DELL\Desktop\uy-textile\backend
.\venv\Scripts\python.exe -m pytest tests/test_notifications.py tests/test_notification_security.py -q
```

Покрыто:

- 10 мелодий: уникальные ID/файлы, файлы существуют, размер > 10 КБ,
  корректный URL;
- определение типа устройства (Android/Windows/iOS/mac/Linux);
- генерация и загрузка VAPID (PEM и raw base64url);
- значения по умолчанию и ограничение диапазонов настроек;
- upsert устройства по endpoint, список, удаление;
- отказ небезопасному `http://` endpoint;
- доставка без устройств → `no_devices`;
- идемпотентность: повторный вызов → `duplicate`, один Push;
- выключенные предпочтения → `skipped`;
- тестовое уведомление игнорирует главный выключатель;
- admin-защита всех endpoint'ов (`401` без пароля и с неверным паролем);
- автоматические уведомления не бросают исключение при недоступной БД;
- в тексте автоматического уведомления нет PII клиента.

Полный backend-набор:

```powershell
.\venv\Scripts\python.exe -m pytest -q
```

Frontend-тесты и сборки:

```powershell
cd C:\Users\DELL\Desktop\uy-textile\frontend
npm test
npm run build

cd C:\Users\DELL\Desktop\uy-textile\admin
npm run build
```

---

## 12. Диагностика

| Симптом | Причина | Что делать |
| --- | --- | --- |
| `vapid_configured: false` | нет ключей и не удалось сгенерировать | проверьте `pywebpush`/`cryptography` в backend, логи старта |
| `no_devices` в журнале | нет активных устройств | подключите устройство в разделе «Мои устройства» |
| Push не приходит при закрытой админке | браузер не держит фон | включите фоновые приложения (Chrome/Edge), отключите экономию батареи |
| Приходит уведомление, но не играет MP3 | админка полностью закрыта | это ограничение платформы; держите PWA открытой/в фоне |
| `403`/`Unauthorized` от Push-сервиса | неверный/сменённый VAPID | перегенерируйте подписку кнопкой «Обновить подписку» |
| `401` в админке | неверный пароль/сессия | войдите заново; проверьте `ADMIN_PASSWORD` |
| `429` | сработал rate limit | подождите минуту |
| `/sw.js` отдаёт HTML | SPA catch-all перехватил файл | поправьте `_redirects`/хостинг, см. 9.2 |
| Устройство помечено неактивным | Push-сервис вернул 404/410 | удалите устройство и подключите заново |
| Дубли уведомлений | разные dedupe-ключи (например, разные статусы) | это ожидаемо: каждый статус — отдельное событие |

Логи backend: Render → backend → Logs. Ищите строки
`Notification <type> for order=...: <status>` и
`notification retry worker error`.

---

## 13. Безопасность

- Все endpoint'ы `/api/notifications/*` защищены существующей admin-авторизацией.
- Приватный VAPID-ключ хранится только на backend (env или PostgreSQL) и
  никогда не возвращается API.
- Подписка валидируется: только `https://` endpoint, обязательные ключи,
  ограничение длины.
- Rate limit защищает от спама Push при угнанной сессии.
- В Push-payload нет имени, телефона и адреса клиента — только номер заказа,
  сумма и число позиций.
- Секреты не коммитятся: `.env` в `.gitignore`, в репозитории только
  `.env.example` с пустыми VAPID.
- Push-ошибки не влияют на создание заказа и оплату: доставка вынесена в
  background task и обёрнута в try/except.

---

## 14. Изменённые и добавленные файлы

Backend:

- `backend/app/models/notifications.py` — три таблицы.
- `backend/app/models/__init__.py` — регистрация моделей.
- `backend/app/services/push_notifications.py` — звук, VAPID, настройки,
  устройства, доставка, дедуп, retry, события заказов.
- `backend/app/routers/notifications.py` — защищённый API.
- `backend/app/routers/orders.py` — Push после commit заказа.
- `backend/app/routers/admin.py` — Push при отмене/смене статуса.
- `backend/app/main.py` — миграции `IF NOT EXISTS`, роутер, retry-воркер.
- `backend/app/config.py` — VAPID и параметры уведомлений.
- `backend/requirements.txt` — `pywebpush`.
- `backend/.env.example` — переменные уведомлений.
- `backend/scripts/generate_notification_sounds.py` — генератор 10 MP3.
- `backend/scripts/generate_vapid_keys.py` — генератор VAPID для Render.
- `backend/app/static/sounds/*.mp3` — 10 мелодий.
- `backend/tests/test_notifications.py`,
  `backend/tests/test_notification_security.py` — тесты.

Admin:

- `admin/src/components/NotificationsPanel.jsx` + `.css` — раздел настроек.
- `admin/src/services/notifications.js` — SW, разрешения, подписка, звук, Push.
- `admin/src/App.jsx` — меню и секция.
- `admin/src/i18n.js` — RU/UZ/UZC.
- `admin/src/main.jsx` — регистрация Service Worker.
- `admin/index.html` — manifest, иконки, PWA-мета.
- `admin/public/sw.js`, `admin/public/manifest.webmanifest`,
  `admin/public/_headers`, иконки.

Документация:

- `ORDER_NOTIFICATIONS_SETUP.md` (этот файл).
- `DEPLOY_RENDER.md` — раздел про VAPID и уведомления.

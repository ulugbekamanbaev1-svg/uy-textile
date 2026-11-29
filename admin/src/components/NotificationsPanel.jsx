import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Bell,
  BellRing,
  Check,
  ChevronDown,
  ChevronUp,
  History,
  Info,
  Laptop,
  Monitor,
  Music2,
  Pause,
  Play,
  Power,
  RefreshCw,
  Repeat,
  Send,
  ShieldAlert,
  ShieldCheck,
  Smartphone,
  Trash2,
  Volume2,
  Wifi,
  WifiOff,
  X,
} from "lucide-react";

import { adminFetch } from "../services/adminApi";
import {
  defaultDeviceName,
  deleteDevice,
  detectDeviceType,
  getCurrentSubscription,
  listenForPush,
  notificationPermission,
  playSound,
  pushSupported,
  requestNotificationPermission,
  setDeviceEnabled,
  stopSound,
  subscribeCurrentDevice,
} from "../services/notifications";
import "./NotificationsPanel.css";

const DEVICE_ICONS = {
  android: Smartphone,
  ios: Smartphone,
  windows: Laptop,
  mac: Laptop,
  linux: Monitor,
  other: Monitor,
};

const DEVICE_LABELS = {
  android: "Android",
  ios: "iPhone / iPad",
  windows: "Windows",
  mac: "Mac",
  linux: "Linux",
  other: "Другое",
};

function fmtDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString();
}

function deliveryText(result) {
  if (!result) return "";
  switch (result.delivery_status) {
    case "sent":
      return `Отправлено на устройств: ${result.sent_count}.`;
    case "partial":
      return `Доставлено на ${result.sent_count}, ошибок: ${result.failed_count}.`;
    case "no_devices":
      return "Нет подключённых устройств. Сначала подключите это устройство.";
    case "skipped":
      return "Уведомления отключены в настройках.";
    case "failed":
      return "Не удалось доставить Push. Проверьте подписку устройства.";
    default:
      return result.delivery_status || "";
  }
}

function editablePayload(settings) {
  return {
    enabled: Boolean(settings.enabled),
    sound_enabled: Boolean(settings.sound_enabled),
    selected_sound: settings.selected_sound,
    volume: Number(settings.volume ?? 80),
    notify_new_orders: Boolean(settings.notify_new_orders),
    notify_cancelled_orders: Boolean(settings.notify_cancelled_orders),
    notify_status_changes: Boolean(settings.notify_status_changes),
    repeat_signal: Number(settings.repeat_signal ?? 1),
    repeat_interval_seconds: Number(settings.repeat_interval_seconds ?? 15),
  };
}

function Switch({ icon: Icon, title, description, checked, onChange, disabled = false }) {
  return (
    <label className={`nt-switch-row ${disabled ? "disabled" : ""}`.trim()}>
      <span className="nt-switch-icon">{Icon ? <Icon size={18} /> : null}</span>
      <span className="nt-switch-text">
        <strong>{title}</strong>
        {description ? <small>{description}</small> : null}
      </span>
      <span className={`nt-switch ${checked ? "on" : ""}`.trim()}>
        <input
          type="checkbox"
          checked={checked}
          disabled={disabled}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span className="nt-switch-track">
          <span className="nt-switch-thumb" />
        </span>
      </span>
    </label>
  );
}

export default function NotificationsPanel({ t }) {
  const [settings, setSettings] = useState(null);
  const [devices, setDevices] = useState([]);
  const [state, setState] = useState("loading");
  const [error, setError] = useState("");
  const [toast, setToast] = useState("");
  const [permission, setPermission] = useState(notificationPermission());
  const [currentHint, setCurrentHint] = useState("");
  const [deviceName, setDeviceName] = useState("");
  const [deviceType, setDeviceType] = useState(detectDeviceType());
  const [busy, setBusy] = useState("");
  const [playingId, setPlayingId] = useState("");
  const [saveState, setSaveState] = useState("idle");
  const [logs, setLogs] = useState([]);
  const [showLogs, setShowLogs] = useState(false);
  const [logsState, setLogsState] = useState("idle");

  const settingsRef = useRef(null);
  const saveTimer = useRef(null);

  useEffect(() => {
    settingsRef.current = settings;
  }, [settings]);

  useEffect(() => {
    const type = detectDeviceType();
    setDeviceType(type);
    setDeviceName((current) => current || defaultDeviceName(type));
  }, []);

  const load = useCallback(async () => {
    setState("loading");
    setError("");
    try {
      const [settingsData, devicesData] = await Promise.all([
        adminFetch("/api/notifications/settings"),
        adminFetch("/api/notifications/devices"),
      ]);
      setSettings(settingsData);
      setDevices(devicesData.items || []);
      setPermission(notificationPermission());
      setState("ready");
    } catch (loadError) {
      setError(loadError.message || "Не удалось загрузить настройки уведомлений");
      setState("error");
    }

    getCurrentSubscription()
      .then((subscription) => {
        setCurrentHint(subscription ? subscription.endpoint.slice(-14) : "");
      })
      .catch(() => setCurrentHint(""));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
      stopSound();
    };
  }, []);

  // Push events reach the page even when it is in the background. Play the
  // selected melody and refresh the device list / toast.
  useEffect(() => {
    const cleanup = listenForPush((payload, kind) => {
      const current = settingsRef.current;
      // Only a fresh push plays audio. A notification click just focuses the
      // page, so replaying the melody there would be confusing.
      if (kind === "UY_PUSH" && current?.enabled && current?.sound_enabled) {
        const sound =
          current.sounds?.find((item) => item.id === payload.sound) ||
          current.sounds?.find((item) => item.id === current.selected_sound);
        if (sound) {
          playSound(
            sound.url,
            payload.volume ?? current.volume,
            payload.repeat ?? current.repeat_signal,
            payload.repeat_interval ?? current.repeat_interval_seconds
          );
        }
      }
      setToast(payload.title || "Новое уведомление");
      if (payload.type && payload.type.startsWith("order")) {
        load();
      }
    });
    return cleanup;
  }, [load]);

  const persist = useCallback(async (next) => {
    setSaveState("saving");
    try {
      const saved = await adminFetch("/api/notifications/settings", {
        method: "PUT",
        body: JSON.stringify(editablePayload(next)),
      });
      setSettings((current) => ({ ...current, ...saved }));
      setSaveState("saved");
      window.setTimeout(() => setSaveState("idle"), 1600);
    } catch (saveError) {
      setSaveState("error");
      setError(saveError.message || "Не удалось сохранить настройки");
    }
  }, []);

  const scheduleSave = useCallback(
    (next) => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
      saveTimer.current = window.setTimeout(() => persist(next), 500);
    },
    [persist]
  );

  const update = useCallback(
    (patch) => {
      setSettings((current) => {
        if (!current) return current;
        const next = { ...current, ...patch };
        scheduleSave(next);
        return next;
      });
    },
    [scheduleSave]
  );

  const selectedSound = useMemo(() => {
    if (!settings?.sounds) return null;
    return (
      settings.sounds.find((sound) => sound.id === settings.selected_sound) ||
      settings.sounds[0]
    );
  }, [settings]);

  const playPreview = (sound) => {
    if (!sound) return;
    stopSound();
    setPlayingId(sound.id);
    playSound(sound.url, settings?.volume ?? 80, 1, 15);
    window.setTimeout(() => setPlayingId(""), 8000);
  };

  const selectSound = (sound) => {
    update({ selected_sound: sound.id });
    playPreview(sound);
  };

  const runTest = async () => {
    setBusy("test");
    setError("");
    stopSound();
    try {
      const result = await adminFetch("/api/notifications/test", { method: "POST" });
      const sound = selectedSound;
      // If this device is subscribed, the Push itself triggers playback via the
      // service worker. Playing here too would double the melody.
      if (settings?.sound_enabled && sound && !currentHint) {
        playSound(
          sound.url,
          settings.volume,
          settings.repeat_signal,
          settings.repeat_interval_seconds
        );
      }
      setToast(deliveryText(result));
    } catch (testError) {
      setError(testError.message || "Не удалось отправить тестовое уведомление");
    } finally {
      setBusy("");
    }
  };

  const connectDevice = async () => {
    setBusy("connect");
    setError("");
    try {
      const device = await subscribeCurrentDevice({ deviceName, deviceType });
      setDevices((current) => [
        device,
        ...current.filter((item) => item.id !== device.id),
      ]);
      setCurrentHint(device.endpoint_hint || "");
      setPermission(notificationPermission());
      setToast("Устройство подключено. Теперь Push будет приходить даже при закрытой админке.");
      update({ enabled: true });
    } catch (connectError) {
      setError(connectError.message || "Не удалось подключить устройство");
    } finally {
      setBusy("");
    }
  };

  const disconnectDevice = async (device) => {
    const isCurrent = Boolean(currentHint && device.endpoint_hint === currentHint);
    if (!window.confirm("Удалить это устройство из списка Push-подписок?")) return;
    setBusy(`device-${device.id}`);
    setError("");
    try {
      await deleteDevice(device.id, { unsubscribeLocal: isCurrent });
      setDevices((current) => current.filter((item) => item.id !== device.id));
      if (isCurrent) setCurrentHint("");
      setToast("Устройство удалено");
    } catch (deleteError) {
      setError(deleteError.message || "Не удалось удалить устройство");
    } finally {
      setBusy("");
    }
  };

  const toggleDevice = async (device) => {
    setBusy(`device-${device.id}`);
    setError("");
    try {
      const updated = await setDeviceEnabled(device.id, !device.is_active);
      setDevices((current) =>
        current.map((item) => (item.id === updated.id ? updated : item))
      );
    } catch (toggleError) {
      setError(toggleError.message || "Не удалось изменить устройство");
    } finally {
      setBusy("");
    }
  };

  const loadLogs = async () => {
    setLogsState("loading");
    try {
      const data = await adminFetch("/api/notifications/logs?limit=20");
      setLogs(data.items || []);
      setLogsState("ready");
    } catch (logError) {
      setError(logError.message || "Не удалось загрузить журнал");
      setLogsState("error");
    }
  };

  const toggleLogs = () => {
    const next = !showLogs;
    setShowLogs(next);
    if (next && logsState === "idle") loadLogs();
  };

  const requestPermissionOnly = async () => {
    setError("");
    try {
      await requestNotificationPermission();
      setPermission(notificationPermission());
      setToast("Разрешение на уведомления выдано");
    } catch (permissionError) {
      setError(permissionError.message || "Разрешение не выдано");
      setPermission(notificationPermission());
    }
  };

  const saveLabel = {
    idle: t("ntAutoSave") || "Изменения сохраняются автоматически",
    saving: t("ntSaving") || "Сохранение…",
    saved: t("ntSaved") || "Сохранено",
    error: t("ntSaveError") || "Ошибка сохранения",
  }[saveState];

  const supported = pushSupported();
  const secure = typeof window !== "undefined" ? window.isSecureContext : false;

  if (state === "loading") {
    return (
      <div className="nt-panel">
        <p className="admin-note">{t("loading") || "Загрузка…"}</p>
      </div>
    );
  }

  if (state === "error" || !settings) {
    return (
      <div className="nt-panel">
        <div className="admin-error">
          <p>{error || "Не удалось загрузить настройки"}</p>
          <button type="button" onClick={load}>
            {t("retry") || "Повторить"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="nt-panel">
      {toast && (
        <div className="nt-toast" role="status">
          <BellRing size={18} />
          <span>{toast}</span>
          <button type="button" onClick={() => setToast("")} aria-label="Закрыть">
            <X size={16} />
          </button>
        </div>
      )}

      {error && (
        <div className="admin-error">
          <p>{error}</p>
          <button type="button" onClick={() => setError("")}>
            {t("dismiss") || "Скрыть"}
          </button>
        </div>
      )}

      <div className="nt-head">
        <div>
          <h2>{t("notificationsTitle") || "Уведомления и звук"}</h2>
          <p className="admin-note">
            {t("notificationsSubtitle") ||
              "Push о новых заказах на Android и Windows, 10 мелодий и громкость."}
          </p>
        </div>
        <div className="nt-head-actions">
          <span className={`nt-save-state ${saveState}`}>{saveLabel}</span>
          <button type="button" className="ghost-admin-button" onClick={load}>
            <RefreshCw size={15} /> {t("refresh") || "Обновить"}
          </button>
        </div>
      </div>

      <div className="nt-status-grid">
        <div className={`nt-status ${settings.enabled ? "ok" : "off"}`}>
          <Bell size={18} />
          <div>
            <strong>{settings.enabled ? "Уведомления включены" : "Уведомления выключены"}</strong>
            <small>{devices.filter((device) => device.is_active).length} активных устройств</small>
          </div>
        </div>
        <div className={`nt-status ${permission === "granted" ? "ok" : "warn"}`}>
          {permission === "granted" ? <ShieldCheck size={18} /> : <ShieldAlert size={18} />}
          <div>
            <strong>
              {permission === "granted"
                ? "Разрешение выдано"
                : permission === "denied"
                  ? "Уведомления запрещены"
                  : "Нужно разрешение"}
            </strong>
            <small>{secure ? "HTTPS подключён" : "Требуется HTTPS"}</small>
          </div>
        </div>
        <div className={`nt-status ${settings.vapid_configured ? "ok" : "warn"}`}>
          <Wifi size={18} />
          <div>
            <strong>Web Push / VAPID</strong>
            <small>
              {settings.vapid_configured
                ? `Ключи: ${settings.vapid_source === "env" ? "Render env" : "PostgreSQL"}`
                : "Ключи не настроены"}
            </small>
          </div>
        </div>
        <div className={`nt-status ${supported ? "ok" : "off"}`}>
          {supported ? <Smartphone size={18} /> : <WifiOff size={18} />}
          <div>
            <strong>{supported ? "Браузер поддерживает Push" : "Push не поддерживается"}</strong>
            <small>{DEVICE_LABELS[deviceType] || deviceType}</small>
          </div>
        </div>
      </div>

      <section className="nt-card">
        <div className="nt-card-head">
          <div>
            <h3>
              <Music2 size={18} /> {t("ntSoundTitle") || "Звук и мелодия"}
            </h3>
            <p className="admin-note">
              {t("ntSoundHint") ||
                "Выберите один из 10 сигналов. Кнопка «Прослушать» работает сразу."}
            </p>
          </div>
          <button
            type="button"
            className="ghost-admin-button"
            onClick={() => playPreview(selectedSound)}
          >
            <Play size={15} /> {t("ntListen") || "Прослушать"}
          </button>
        </div>

        <Switch
          icon={Bell}
          title={t("ntEnabled") || "Главный переключатель уведомлений"}
          description="Выключение останавливает все Push о заказах."
          checked={settings.enabled}
          onChange={(value) => update({ enabled: value })}
        />

        <Switch
          icon={Volume2}
          title={t("ntSoundEnabled") || "Звук уведомлений"}
          description="Системное уведомление показывается всегда; звук — когда это разрешает ОС."
          checked={settings.sound_enabled}
          onChange={(value) => update({ sound_enabled: value })}
        />

        <div className="nt-volume-row">
          <Volume2 size={18} />
          <span>{t("ntVolume") || "Громкость"}</span>
          <input
            type="range"
            min="0"
            max="100"
            step="1"
            value={settings.volume}
            onChange={(event) => update({ volume: Number(event.target.value) })}
            onMouseUp={() => playPreview(selectedSound)}
            onTouchEnd={() => playPreview(selectedSound)}
          />
          <strong>{settings.volume}%</strong>
        </div>

        <div className="nt-sounds">
          {settings.sounds.map((sound) => {
            const isSelected = sound.id === settings.selected_sound;
            const isPlaying = playingId === sound.id;
            return (
              <div
                key={sound.id}
                className={`nt-sound ${isSelected ? "selected" : ""}`.trim()}
                role="button"
                tabIndex={0}
                onClick={() => selectSound(sound)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    selectSound(sound);
                  }
                }}
              >
                <span className="nt-sound-number">{String(sound.number).padStart(2, "0")}</span>
                <span className="nt-sound-body">
                  <strong>{sound.name}</strong>
                  <small>{sound.description}</small>
                </span>
                <span className="nt-sound-actions">
                  <button
                    type="button"
                    className="nt-icon-button"
                    onClick={(event) => {
                      event.stopPropagation();
                      playPreview(sound);
                    }}
                    aria-label={`Прослушать ${sound.name}`}
                  >
                    {isPlaying ? <Pause size={16} /> : <Play size={16} />}
                  </button>
                  <span className={`nt-radio ${isSelected ? "checked" : ""}`.trim()}>
                    {isSelected ? <Check size={14} /> : null}
                  </span>
                </span>
              </div>
            );
          })}
        </div>

        <div className="nt-repeat-row">
          <div className="nt-repeat-block">
            <Repeat size={18} />
            <label>
              <span>{t("ntRepeat") || "Повтор сигнала"}</span>
              <select
                value={settings.repeat_signal}
                onChange={(event) => update({ repeat_signal: Number(event.target.value) })}
              >
                {[1, 2, 3, 4, 5].map((value) => (
                  <option key={value} value={value}>
                    {value === 1 ? "1 раз" : `${value} раза`}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="nt-repeat-block">
            <label>
              <span>{t("ntRepeatInterval") || "Интервал повтора, сек"}</span>
              <input
                type="number"
                min="5"
                max="120"
                step="5"
                value={settings.repeat_interval_seconds}
                onChange={(event) =>
                  update({ repeat_interval_seconds: Number(event.target.value) })
                }
              />
            </label>
          </div>
        </div>

        <div className="nt-events">
          <Switch
            icon={BellRing}
            title={t("ntNewOrders") || "Новые заказы"}
            checked={settings.notify_new_orders}
            onChange={(value) => update({ notify_new_orders: value })}
          />
          <Switch
            icon={X}
            title={t("ntCancelledOrders") || "Отмена заказа"}
            checked={settings.notify_cancelled_orders}
            onChange={(value) => update({ notify_cancelled_orders: value })}
          />
          <Switch
            icon={History}
            title={t("ntStatusChanges") || "Изменение статуса"}
            checked={settings.notify_status_changes}
            onChange={(value) => update({ notify_status_changes: value })}
          />
        </div>

        <div className="nt-test-row">
          <button
            type="button"
            className="nt-primary-button"
            onClick={runTest}
            disabled={busy === "test"}
          >
            <Send size={16} />
            {busy === "test"
              ? t("ntSending") || "Отправка…"
              : t("ntTest") || "Тестовое уведомление"}
          </button>
          <span className="admin-note">
            {t("ntTestHint") ||
              "Отправит реальный Push на все подключённые устройства и проиграет мелодию здесь."}
          </span>
        </div>
      </section>

      <section className="nt-card">
        <div className="nt-card-head">
          <div>
            <h3>
              <Laptop size={18} /> {t("ntDevicesTitle") || "Мои устройства"}
            </h3>
            <p className="admin-note">
              {t("ntDevicesHint") ||
                "Подключите телефон и ноутбук. Push приходит, даже когда админка закрыта."}
            </p>
          </div>
          <button type="button" className="ghost-admin-button" onClick={load}>
            <RefreshCw size={15} /> {t("refresh") || "Обновить"}
          </button>
        </div>

        <div className="nt-connect-box">
          <div className="nt-connect-fields">
            <label>
              <span>{t("ntDeviceName") || "Название устройства"}</span>
              <input
                value={deviceName}
                onChange={(event) => setDeviceName(event.target.value)}
                maxLength={120}
                placeholder={defaultDeviceName(deviceType)}
              />
            </label>
            <label>
              <span>{t("ntDeviceType") || "Тип"}</span>
              <select
                value={deviceType}
                onChange={(event) => setDeviceType(event.target.value)}
              >
                {Object.entries(DEVICE_LABELS).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="nt-connect-actions">
            {currentHint ? (
              <span className="nt-current-badge">
                <ShieldCheck size={15} /> Это устройство подключено
              </span>
            ) : null}
            <button
              type="button"
              className="nt-primary-button"
              onClick={connectDevice}
              disabled={busy === "connect" || !supported}
            >
              <Bell size={16} />
              {busy === "connect"
                ? t("ntConnecting") || "Подключение…"
                : currentHint
                  ? t("ntReconnect") || "Обновить подписку"
                  : t("ntConnect") || "Подключить это устройство"}
            </button>
            {permission !== "granted" && supported ? (
              <button type="button" className="ghost-admin-button" onClick={requestPermissionOnly}>
                {t("ntAllow") || "Разрешить уведомления"}
              </button>
            ) : null}
          </div>
          {!secure ? (
            <div className="nt-warning">
              <ShieldAlert size={16} />
              <span>
                Web Push требует HTTPS. На Render используется HTTPS автоматически; localhost
                тоже разрешён.
              </span>
            </div>
          ) : null}
          {permission === "denied" ? (
            <div className="nt-warning">
              <ShieldAlert size={16} />
              <span>
                Уведомления запрещены в настройках браузера. Откройте значок замка в адресной
                строке → «Уведомления» → «Разрешить», затем обновите страницу.
              </span>
            </div>
          ) : null}
        </div>

        <div className="nt-device-list">
          {devices.map((device) => {
            const Icon = DEVICE_ICONS[device.device_type] || Monitor;
            const isCurrent = Boolean(currentHint && device.endpoint_hint === currentHint);
            return (
              <div className={`nt-device ${device.is_active ? "" : "inactive"}`.trim()} key={device.id}>
                <span className="nt-device-icon">
                  <Icon size={20} />
                </span>
                <div className="nt-device-info">
                  <strong>
                    {device.device_name}
                    {isCurrent ? <span className="nt-current-dot"> • это устройство</span> : null}
                  </strong>
                  <small>
                    {DEVICE_LABELS[device.device_type] || device.device_type} · добавлено{" "}
                    {fmtDate(device.created_at)}
                  </small>
                  <small>
                    {device.is_active ? (
                      <>
                        <Wifi size={12} /> Активна · последнее использование{" "}
                        {fmtDate(device.last_used_at)}
                      </>
                    ) : (
                      <>
                        <WifiOff size={12} /> Отключена
                      </>
                    )}
                  </small>
                  {device.last_error ? (
                    <small className="nt-device-error">{device.last_error}</small>
                  ) : null}
                </div>
                <div className="nt-device-actions">
                  <button
                    type="button"
                    className="ghost-admin-button"
                    onClick={() => toggleDevice(device)}
                    disabled={busy === `device-${device.id}`}
                  >
                    <Power size={14} /> {device.is_active ? "Отключить" : "Включить"}
                  </button>
                  <button
                    type="button"
                    className="nt-danger-button"
                    onClick={() => disconnectDevice(device)}
                    disabled={busy === `device-${device.id}`}
                  >
                    <Trash2 size={14} /> Удалить
                  </button>
                </div>
              </div>
            );
          })}
          {!devices.length && (
            <p className="admin-note">
              Пока нет устройств. Нажмите «Подключить это устройство» на телефоне и на ноутбуке.
            </p>
          )}
        </div>
      </section>

      <section className="nt-card">
        <button type="button" className="nt-logs-toggle" onClick={toggleLogs}>
          <span>
            <History size={18} /> {t("ntLogs") || "Журнал доставки"}
          </span>
          {showLogs ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
        </button>

        {showLogs && (
          <div className="nt-logs">
            {logsState === "loading" && <p className="admin-note">Загрузка…</p>}
            {logsState === "ready" && !logs.length && (
              <p className="admin-note">Журнал пока пуст.</p>
            )}
            {logs.map((log) => (
              <div className="nt-log-row" key={log.id}>
                <span className={`nt-log-status ${log.delivery_status}`}>
                  {log.delivery_status}
                </span>
                <div>
                  <strong>{log.title}</strong>
                  <small>{log.message}</small>
                </div>
                <span className="nt-log-meta">
                  {fmtDate(log.created_at)} · {log.sent_count}/{log.sent_count + log.failed_count}
                </span>
              </div>
            ))}
            <button type="button" className="ghost-admin-button" onClick={loadLogs}>
              <RefreshCw size={14} /> Обновить журнал
            </button>
          </div>
        )}
      </section>

      <div className="nt-note">
        <Info size={16} />
        <p>
          <strong>Ограничение платформы:</strong> при полностью закрытой админке Service Worker
          показывает системное уведомление, но браузер не разрешает играть произвольный MP3.
          Выбранная мелодия играет, когда админка открыта (в том числе в фоне) или установлена как
          PWA. На Android для установки откройте админку в Chrome → меню → «Установить
          приложение». На Windows: Chrome/Edge → значок установки в адресной строке.
        </p>
      </div>
    </div>
  );
}

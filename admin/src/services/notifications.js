import { adminFetch, assetUrl } from "./adminApi";

const SW_URL = "/sw.js";
const CHANNEL_NAME = "uy-notifications";

let currentAudio = null;
let currentTimer = null;

export function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const rawData = window.atob(base64);
  const output = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; i += 1) {
    output[i] = rawData.charCodeAt(i);
  }
  return output;
}

function bytesEqual(a, b) {
  if (!a || !b) return false;
  const left = a instanceof Uint8Array ? a : new Uint8Array(a);
  const right = b instanceof Uint8Array ? b : new Uint8Array(b);
  if (left.length !== right.length) return false;
  for (let i = 0; i < left.length; i += 1) {
    if (left[i] !== right[i]) return false;
  }
  return true;
}

export function detectDeviceType() {
  const ua = (navigator.userAgent || "").toLowerCase();
  if (ua.includes("android")) return "android";
  if (/iphone|ipad|ipod/.test(ua)) return "ios";
  if (ua.includes("windows")) return "windows";
  if (/macintosh|mac os|macos/.test(ua)) return "mac";
  if (ua.includes("linux")) return "linux";
  return "other";
}

export function defaultDeviceName(type = detectDeviceType()) {
  return (
    {
      android: "Android телефон",
      ios: "iPhone / iPad",
      windows: "Windows ноутбук",
      mac: "Mac",
      linux: "Linux",
      other: "Устройство",
    }[type] || "Устройство"
  );
}

export function pushSupported() {
  return (
    typeof window !== "undefined" &&
    "serviceWorker" in navigator &&
    "PushManager" in window &&
    "Notification" in window
  );
}

export function notificationPermission() {
  if (typeof window === "undefined" || !("Notification" in window)) return "unsupported";
  return Notification.permission;
}

export async function registerServiceWorker() {
  if (!("serviceWorker" in navigator)) return null;
  try {
    return await navigator.serviceWorker.register(SW_URL, { scope: "/" });
  } catch (error) {
    console.warn("Service worker registration failed", error);
    return null;
  }
}

export async function requestNotificationPermission() {
  if (!("Notification" in window)) {
    throw new Error("Браузер не поддерживает уведомления");
  }
  const permission = await Notification.requestPermission();
  if (permission !== "granted") {
    throw new Error("Разрешение на уведомления не выдано");
  }
  return permission;
}

async function getVapidKey() {
  const data = await adminFetch("/api/notifications/vapid-public-key");
  if (!data?.public_key) {
    throw new Error("VAPID public key не настроен на backend");
  }
  return data.public_key;
}

export async function getCurrentSubscription() {
  if (!("serviceWorker" in navigator)) return null;
  try {
    const registration = await navigator.serviceWorker.ready;
    return await registration.pushManager.getSubscription();
  } catch (error) {
    return null;
  }
}

export async function subscribeCurrentDevice({ deviceName, deviceType } = {}) {
  if (!pushSupported()) {
    throw new Error("Этот браузер не поддерживает Web Push");
  }
  if (!window.isSecureContext) {
    throw new Error("Web Push работает только по HTTPS (или на localhost)");
  }

  await registerServiceWorker();
  await requestNotificationPermission();

  const publicKey = await getVapidKey();
  const applicationServerKey = urlBase64ToUint8Array(publicKey);
  const registration = await navigator.serviceWorker.ready;

  let subscription = await registration.pushManager.getSubscription();

  // A subscription created with an old VAPID key cannot be used anymore.
  if (subscription) {
    const existingKey = subscription.options?.applicationServerKey;
    if (existingKey && !bytesEqual(new Uint8Array(existingKey), applicationServerKey)) {
      await subscription.unsubscribe();
      subscription = null;
    }
  }

  if (!subscription) {
    subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey,
    });
  }

  const json = subscription.toJSON();
  if (!json.endpoint || !json.keys?.p256dh || !json.keys?.auth) {
    throw new Error("Браузер вернул неполную Push-подписку");
  }

  const type = deviceType || detectDeviceType();
  const data = await adminFetch("/api/notifications/subscribe", {
    method: "POST",
    body: JSON.stringify({
      endpoint: json.endpoint,
      keys: { p256dh: json.keys.p256dh, auth: json.keys.auth },
      device_name: (deviceName || "").trim() || defaultDeviceName(type),
      device_type: type,
    }),
  });

  return data.device;
}

export async function deleteDevice(deviceId, { unsubscribeLocal = false } = {}) {
  if (unsubscribeLocal) {
    const subscription = await getCurrentSubscription();
    if (subscription) {
      try {
        await subscription.unsubscribe();
      } catch (error) {
        // The server-side record is still removed below.
      }
    }
  }
  await adminFetch(`/api/notifications/devices/${deviceId}`, { method: "DELETE" });
}

export async function setDeviceEnabled(deviceId, enabled) {
  const action = enabled ? "enable" : "disable";
  const data = await adminFetch(`/api/notifications/devices/${deviceId}/${action}`, {
    method: "POST",
  });
  return data.device;
}

export function stopSound() {
  if (currentTimer) {
    clearInterval(currentTimer);
    currentTimer = null;
  }
  if (currentAudio) {
    try {
      currentAudio.pause();
      currentAudio.currentTime = 0;
    } catch (error) {
      // ignore
    }
    currentAudio = null;
  }
}

export function playSound(soundUrl, volume = 80, repeat = 1, intervalSeconds = 15) {
  if (!soundUrl) return () => {};
  stopSound();

  const audio = new Audio(assetUrl(soundUrl));
  audio.preload = "auto";
  audio.volume = Math.max(0, Math.min(1, Number(volume ?? 80) / 100));
  currentAudio = audio;

  const playOnce = () => {
    try {
      audio.currentTime = 0;
      const promise = audio.play();
      if (promise && typeof promise.catch === "function") {
        promise.catch(() => {
          // Autoplay can be blocked until the first user interaction.
        });
      }
    } catch (error) {
      // ignore
    }
  };

  playOnce();

  const total = Math.max(1, Math.min(5, Number(repeat) || 1));
  if (total > 1) {
    let played = 1;
    const delay = Math.max(5, Math.min(120, Number(intervalSeconds) || 15)) * 1000;
    currentTimer = setInterval(() => {
      played += 1;
      playOnce();
      if (played >= total) {
        clearInterval(currentTimer);
        currentTimer = null;
      }
    }, delay);
  }

  return stopSound;
}

export function listenForPush(handler) {
  const cleanups = [];

  const onMessage = (event) => {
    const data = event.data || {};
    if (data.type === "UY_PUSH" || data.type === "UY_PUSH_CLICK") {
      handler(data.payload || {}, data.type);
    }
  };

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.addEventListener("message", onMessage);
    cleanups.push(() => navigator.serviceWorker.removeEventListener("message", onMessage));
  }

  let channel = null;
  try {
    channel = new BroadcastChannel(CHANNEL_NAME);
    channel.onmessage = (event) => {
      const data = event.data || {};
      if (data.type === "UY_PUSH") handler(data.payload || {}, "UY_PUSH");
    };
    cleanups.push(() => {
      channel.close();
    });
  } catch (error) {
    // BroadcastChannel is optional.
  }

  return () => cleanups.forEach((fn) => fn());
}

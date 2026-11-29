export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const API_URL_STORAGE_KEY = "admin_api_url";
const ADMIN_PASSWORD_STORAGE_KEY = "admin_password"; // legacy, migrated away
const DEFAULT_LOCAL_API = "http://localhost:8000";

let csrfTokenMemory = "";

function normalizeUrl(url) {
  return String(url || "").trim().replace(/\/+$/, "");
}

function isLocalHost() {
  if (typeof window === "undefined") return true;
  const { hostname, protocol } = window.location;
  return (
    protocol === "file:" ||
    hostname === "localhost" ||
    hostname === "127.0.0.1" ||
    hostname === "0.0.0.0"
  );
}

export function resolveApiBase() {
  const fromEnv = normalizeUrl(import.meta.env.VITE_API_URL);
  if (fromEnv) return fromEnv;
  if (typeof window !== "undefined") {
    try {
      const saved = normalizeUrl(window.localStorage.getItem(API_URL_STORAGE_KEY));
      if (saved) return saved;
    } catch {}
  }
  if (isLocalHost()) return DEFAULT_LOCAL_API;
  return normalizeUrl(import.meta.env.VITE_API_URL) || "https://uy-textile-bot.onrender.com";
}

export let API_BASE = resolveApiBase();

export function setApiBase(url) {
  const normalized = normalizeUrl(url);
  if (typeof window !== "undefined") {
    if (normalized) window.localStorage.setItem(API_URL_STORAGE_KEY, normalized);
    else window.localStorage.removeItem(API_URL_STORAGE_KEY);
  }
  API_BASE = resolveApiBase();
  return API_BASE;
}

function telegramInitData() {
  try {
    return window.Telegram?.WebApp?.initData || "";
  } catch {
    return "";
  }
}

function utf8ToBase64(str) {
  const bytes = new TextEncoder().encode(str);
  let binary = "";
  bytes.forEach((b) => (binary += String.fromCharCode(b)));
  return btoa(binary);
}

// Legacy helpers kept for backward compatibility with older UI parts/tests.
export function getStoredPassword() {
  try {
    const sessionValue = window.sessionStorage.getItem(ADMIN_PASSWORD_STORAGE_KEY) || "";
    if (sessionValue) return sessionValue;
    const legacy = window.localStorage.getItem(ADMIN_PASSWORD_STORAGE_KEY) || "";
    if (legacy) {
      // Do not keep legacy password around.
      window.localStorage.removeItem(ADMIN_PASSWORD_STORAGE_KEY);
    }
    return "";
  } catch {
    return "";
  }
}

export function setStoredPassword(password) {
  const value = String(password || "");
  try {
    // Never persist admin password in browser storage after session hardening.
    window.sessionStorage.removeItem(ADMIN_PASSWORD_STORAGE_KEY);
    window.localStorage.removeItem(ADMIN_PASSWORD_STORAGE_KEY);
  } catch {}
  return value;
}

export function clearStoredPassword() {
  try {
    window.sessionStorage.removeItem(ADMIN_PASSWORD_STORAGE_KEY);
    window.localStorage.removeItem(ADMIN_PASSWORD_STORAGE_KEY);
  } catch {}
}

function readCsrfCookie() {
  if (typeof document === "undefined") return "";
  const match = document.cookie.match(/(?:^|;\s*)uy_admin_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

export function getCsrfToken() {
  return csrfTokenMemory || readCsrfCookie();
}

export function setCsrfToken(token) {
  csrfTokenMemory = String(token || "");
}

export function clearCsrfToken() {
  csrfTokenMemory = "";
}

function adminHeaders(extraHeaders = {}, options = {}) {
  const headers = new Headers(extraHeaders || {});
  const initData = telegramInitData();
  if (initData) headers.set("X-Telegram-Init-Data", initData);

  // Optional legacy Basic Auth fallback (only if explicitly provided by env; no stored password).
  const envPassword = import.meta.env.VITE_ADMIN_PASSWORD || "";
  if (!initData && envPassword) {
    headers.set("Authorization", `Basic ${utf8ToBase64(`admin:${envPassword}`)}`);
  }

  const method = String(options.method || "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  return headers;
}

export async function adminFetch(path, options = {}) {
  const headers = adminHeaders(options.headers || {}, options);
  const isFormData = options.body instanceof FormData;
  if (options.body && !isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
      credentials: "include",
    });
  } catch {
    throw new ApiError("Сервер недоступен. Проверьте адрес API и CORS.", 0);
  }

  // Keep CSRF token in sync if backend rotates it.
  const nextCsrf = response.headers.get("x-csrf-token");
  if (nextCsrf) setCsrfToken(nextCsrf);

  if (!response.ok) {
    let message = "Не удалось выполнить запрос";
    try {
      const data = await response.json();
      if (typeof data.detail === "string") message = data.detail;
    } catch {}
    throw new ApiError(message, response.status);
  }

  if (response.status === 204) return null;
  const contentType = response.headers.get("content-type") || "";
  if (!contentType.toLowerCase().includes("json")) {
    throw new ApiError(
      "Сервер вернул не JSON. Похоже, в настройках указан неверный адрес API.",
      response.status
    );
  }
  return response.json();
}

export async function adminDownload(path, filename = "export.csv") {
  const headers = adminHeaders({}, { method: "GET" });
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      headers,
      credentials: "include",
    });
  } catch {
    throw new ApiError("Сервер недоступен. Проверьте адрес API и CORS.", 0);
  }
  if (!response.ok) {
    throw new ApiError("Не удалось скачать файл", response.status);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

export function assetUrl(path) {
  if (!path) return "";
  return /^https?:\/\//i.test(path) ? path : `${API_BASE}${path}`;
}

export async function adminLogin(password) {
  const data = await adminFetch("/api/auth/admin/login", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

export async function adminLogout() {
  try {
    await adminFetch("/api/auth/admin/logout", { method: "POST" });
  } finally {
    clearCsrfToken();
    clearStoredPassword();
  }
}

export async function adminSession() {
  const data = await adminFetch("/api/auth/admin/session");
  if (data?.csrf_token) setCsrfToken(data.csrf_token);
  return data;
}

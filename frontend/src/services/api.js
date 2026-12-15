const defaultHost =
  typeof window !== "undefined" && window.location && window.location.hostname
    ? window.location.hostname
    : "127.0.0.1";

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ||
  (typeof window !== "undefined" && window.location?.protocol === "https:"
    ? "https://MISSING-VITE-API-BASE-URL"
    : `http://${defaultHost}:5000`)
).replace(/\/+$/, "");

const TOKEN_KEYS = {
  normal: "dg_token_normal",
  duress: "dg_token_duress",
  admin: "dg_token_admin",
};

export function getToken(area) {
  return sessionStorage.getItem(TOKEN_KEYS[area]) || "";
}

export function setToken(area, token) {
  if (token) sessionStorage.setItem(TOKEN_KEYS[area], token);
  else sessionStorage.removeItem(TOKEN_KEYS[area]);
}

export async function apiRequest(
  path,
  { method = "GET", body = null, authArea = null, timeoutMs = 7000 } = {}
) {
  const headers = { "Content-Type": "application/json" };
  if (authArea) {
    const token = getToken(authArea);
    if (token) headers.Authorization = `Bearer ${token}`;
  }

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      credentials: "include",
      body: body ? JSON.stringify(body) : null,
      signal: controller.signal,
    });
    const data = await response.json().catch(() => ({}));
    return { ok: response.ok, status: response.status, networkError: false, data };
  } catch (err) {
    return {
      ok: false,
      status: 0,
      networkError: true,
      data: {
        error:
          err?.name === "AbortError"
            ? `Backend request timed out (${API_BASE_URL})`
            : `Unable to reach DuoGuard Flask server (${API_BASE_URL})`,
      },
    };
  } finally {
    clearTimeout(timer);
  }
}

export function formatTimestamp(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}


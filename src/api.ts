// Talks to the Python core (HTTP + WebSocket).
import { t } from "./i18n";

let base = "";

export async function initApi(): Promise<string> {
  if ("__TAURI_INTERNALS__" in window) {
    const { invoke } = await import("@tauri-apps/api/core");
    base = await invoke<string>("api_base");
  } else if (location.port === "5173") {
    // vite dev server in a normal browser
    base = "http://127.0.0.1:8081";
  } else {
    // headless mode: UI is served by the core itself
    base = location.origin;
  }
  return base;
}

export function apiBase(): string {
  return base;
}

/** POST returning the raw response bytes (exports). */
async function postBytes(path: string, body: unknown): Promise<Uint8Array> {
  const res = await fetch(base + path, {
    method: "POST",
    headers: { "X-PostScope": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      msg = (await res.json()).detail ?? msg;
    } catch {
      /* not json */
    }
    throw new Error(msg);
  }
  return new Uint8Array(await res.arrayBuffer());
}

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "X-PostScope": "1" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(base + path, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const j = await res.json();
      if (j.detail) msg = j.detail;
    } catch {
      /* not json */
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  postBytes,
  get: <T>(p: string) => req<T>("GET", p),
  post: <T>(p: string, b: unknown = {}) => req<T>("POST", p, b),
  put: <T>(p: string, b: unknown) => req<T>("PUT", p, b),
  patch: <T>(p: string, b: unknown) => req<T>("PATCH", p, b),
  del: <T>(p: string) => req<T>("DELETE", p),
};

export async function waitForCore(timeoutMs = 30000): Promise<void> {
  const start = Date.now();
  for (;;) {
    try {
      await api.get("/api/status");
      return;
    } catch {
      if (Date.now() - start > timeoutMs) throw new Error(t("Core not reachable at {url}", { url: base }));
      await new Promise((r) => setTimeout(r, 400));
    }
  }
}

export function connectWs(onMessage: (msg: any) => void, onState: (open: boolean) => void): void {
  const url = base.replace(/^http/, "ws") + "/ws";
  const open = () => {
    const ws = new WebSocket(url);
    ws.onopen = () => onState(true);
    ws.onmessage = (e) => {
      try {
        onMessage(JSON.parse(e.data));
      } catch {
        /* ignore */
      }
    };
    ws.onclose = () => {
      onState(false);
      setTimeout(open, 1000);
    };
  };
  open();
}

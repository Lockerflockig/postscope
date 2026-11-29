// Intercept editor in its own window ("popout").
// Tauri: second webview window (Rust command open_intercept_window), browser: window.open.
// While the popout is open it writes a heartbeat to localStorage (same origin as the main
// window), so the main window doesn't also pop up its intercept dialog.

const HEARTBEAT_KEY = "postscope.interceptPopout";
const HEARTBEAT_MS = 1000;

export const isInterceptPopout = new URLSearchParams(location.search).get("view") === "intercept";

export function popoutAlive(): boolean {
  const t = Number(localStorage.getItem(HEARTBEAT_KEY) || 0);
  return Date.now() - t < HEARTBEAT_MS * 3;
}

export function startHeartbeat(): void {
  const beat = () => localStorage.setItem(HEARTBEAT_KEY, String(Date.now()));
  beat();
  setInterval(beat, HEARTBEAT_MS);
  window.addEventListener("beforeunload", () => localStorage.removeItem(HEARTBEAT_KEY));
}

export async function openInterceptWindow(): Promise<void> {
  if ("__TAURI_INTERNALS__" in window) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_intercept_window");
  } else {
    window.open(`${location.pathname}?view=intercept`, "postscope-intercept", "width=1100,height=800");
  }
}

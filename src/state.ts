import { computed, reactive, watch } from "vue";
import { api, connectWs } from "./api";
import { i18n, setLang, t } from "./i18n";
import { isInterceptPopout, popoutAlive } from "./util/popout";
import { timeOpts } from "./util/format";
import type { AutomationStatus, FlowSummary, Intercept, NetSimStatus, Rule, SequenceStatus, Session, Settings, Status, TestScript, ThrottleStatus } from "./types";

interface Toast {
  id: number;
  kind: "info" | "error";
  text: string;
}

export const state = reactive({
  ready: false,
  bootError: "" as string,
  wsOpen: false,
  status: null as Status | null,
  settings: null as Settings | null,
  sessions: [] as Session[],
  currentSessionId: 0, // session receiving new captures
  viewSessionId: 0, // session shown in the UI
  flows: [] as FlowSummary[],
  selectedId: null as number | null,
  detailTab: "request" as "request" | "response" | "diff" | "headers",
  showShortcuts: false,
  endpointFilter: null as string | null,
  search: "",
  fullText: false, // search also request/response bodies and headers (in the core)
  ftHits: new Map<number, string[]>(), // flow id -> fields where the full-text search matched
  ftError: "",
  follow: true,
  flowVersion: {} as Record<number, number>, // bumps when a flow updates -> detail refetch
  lightbox: null as string | null,
  showSettings: false,
  showRules: false,
  rules: [] as Rule[],
  intercepts: [] as Intercept[],
  throttle: { preset: "off", conditions: null, tabs: 0, error: null, backend: "cdp" } as ThrottleStatus,
  showIntercepts: false,
  showExport: false,
  showAutomation: false,
  showNetSim: false,
  showScenario: false,
  scenarioTab: "export" as "export" | "import" | "sequence",
  sequence: { items: [], index: -1, running: false, busy: false, use_settings: false, auto: null, sessions: {}, notes: {}, error: null } as SequenceStatus,
  resendId: null as number | null, // flow shown in the "Edit and resend" dialog
  netsim: { available: false, missing: [], running: false, starting: false, profile: null, draft: null, interfaces: [], mode: "",
    outage_left_s: 0, current: null, error: null, presets: {} } as NetSimStatus,
  automation: { mode: "idle", script_id: null, progress: null, error: null } as AutomationStatus,
  scripts: [] as TestScript[],
  runFinished: 0, // bumps when a test run ends -> panel reloads results
  toasts: [] as Toast[],
});

let toastId = 0;
export function toast(text: string, kind: Toast["kind"] = "info", ms = 5000): void {
  const id = ++toastId;
  state.toasts.push({ id, kind, text });
  setTimeout(() => {
    const i = state.toasts.findIndex((t) => t.id === id);
    if (i >= 0) state.toasts.splice(i, 1);
  }, ms);
}

export async function run<T>(fn: () => Promise<T>): Promise<T | undefined> {
  try {
    return await fn();
  } catch (e) {
    toast(e instanceof Error ? e.message : String(e), "error", 8000);
    return undefined;
  }
}

export async function loadStatus(): Promise<void> {
  state.status = await api.get<Status>("/api/status");
}

export async function loadSettings(): Promise<void> {
  applySettings(await api.get<Settings>("/api/settings"));
}

function applySettings(s: Settings): void {
  state.settings = s;
  if (s.ui?.language && s.ui.language !== i18n.lang) setLang(s.ui.language);
  Object.assign(timeOpts, { zone: s.ui?.time_zone || "local", format: s.ui?.date_format || "iso", ms: s.ui?.show_ms ?? true });
}

function setIntercepts(items: Intercept[]): void {
  const known = new Set(state.intercepts.map((i) => i.id));
  state.intercepts = items;
  // open the editor when something new is held, unless it is open in its own window
  if (items.some((i) => !known.has(i.id)) && !isInterceptPopout && !popoutAlive()) state.showIntercepts = true;
  if (!items.length) state.showIntercepts = false;
}

export async function loadIntercepts(): Promise<void> {
  setIntercepts((await api.get<{ intercepts: Intercept[] }>("/api/intercepts")).intercepts);
}

export async function loadThrottle(): Promise<void> {
  state.throttle = await api.get<ThrottleStatus>("/api/throttle");
}

export async function loadAutomation(): Promise<void> {
  const r = await api.get<{ status: AutomationStatus; scripts: TestScript[] }>("/api/automation");
  state.automation = r.status;
  state.scripts = r.scripts;
}

export async function loadSequence(): Promise<void> {
  state.sequence = await api.get<SequenceStatus>("/api/sequence");
}

export async function loadNetSim(): Promise<void> {
  state.netsim = await api.get<NetSimStatus>("/api/netsim");
}

export async function loadRules(): Promise<void> {
  state.rules = (await api.get<{ rules: Rule[] }>("/api/rules")).rules;
}

export async function loadSessions(): Promise<void> {
  const r = await api.get<{ sessions: Session[]; current: number }>("/api/sessions");
  const followCurrent = state.viewSessionId === state.currentSessionId || state.viewSessionId === 0;
  state.sessions = r.sessions;
  const prevCurrent = state.currentSessionId;
  state.currentSessionId = r.current;
  if (!r.sessions.some((s) => s.id === state.viewSessionId) || (followCurrent && prevCurrent !== r.current)) {
    await viewSession(r.current);
  }
}

export async function loadFlows(): Promise<void> {
  const r = await api.get<{ flows: FlowSummary[] }>(`/api/flows?session_id=${state.viewSessionId}`);
  state.flows = r.flows;
}

export async function viewSession(id: number): Promise<void> {
  state.viewSessionId = id;
  state.selectedId = null;
  state.endpointFilter = null;
  await loadFlows();
}

function upsertFlow(f: FlowSummary): void {
  if (f.session_id !== state.viewSessionId) return;
  if (state.fullText && state.search.trim()) scheduleFullText(1000, true);
  const i = state.flows.findIndex((x) => x.id === f.id);
  if (i >= 0) state.flows[i] = f;
  else state.flows.push(f);
  state.flowVersion[f.id] = (state.flowVersion[f.id] || 0) + 1;
  const s = state.sessions.find((x) => x.id === f.session_id);
  if (s && i < 0) s.flow_count++;
}

export function startLive(): void {
  connectWs(
    async (msg) => {
      if (msg.type === "flow") upsertFlow(msg.flow);
      else if (msg.type === "sessions") await run(loadSessions);
      else if (msg.type === "settings") applySettings(msg.settings);
      else if (msg.type === "flows_changed") await run(loadFlows);
      else if (msg.type === "rules") state.rules = msg.rules;
      else if (msg.type === "intercepts") setIntercepts(msg.intercepts);
      else if (msg.type === "throttle") state.throttle = msg.throttle;
      else if (msg.type === "direct" && state.status) state.status.direct = msg.direct;
      else if (msg.type === "netsim") state.netsim = msg.netsim;
      else if (msg.type === "netsim_values") {
        state.netsim.current = msg.current;
        if ("radio_asleep" in msg) state.netsim.radio_asleep = msg.radio_asleep;
        if ("dns_stats" in msg) state.netsim.dns_stats = msg.dns_stats;
      }
      else if (msg.type === "sequence") state.sequence = msg.sequence;
      else if (msg.type === "automation") {
        state.automation = msg.automation;
        if (msg.steps) {
          const s = state.scripts.find((x) => x.id === msg.automation.script_id);
          if (s) s.steps = msg.steps;
        }
        if (msg.run_finished) state.runFinished++;
      } else if (msg.type === "automation_scripts") state.scripts = msg.scripts;
    },
    async (open) => {
      const wasClosed = !state.wsOpen;
      state.wsOpen = open;
      // after reconnect, resync everything we might have missed
      if (open && wasClosed && state.ready) {
        await run(async () => {
          await loadStatus();
          await loadSessions();
          await loadFlows();
        });
      }
    },
  );
}

export const endpoints = computed(() => {
  const map = new Map<string, { endpoint: string; count: number; last: number; errors: number }>();
  for (const f of state.flows) {
    let e = map.get(f.endpoint);
    if (!e) {
      e = { endpoint: f.endpoint, count: 0, last: 0, errors: 0 };
      map.set(f.endpoint, e);
    }
    e.count++;
    e.last = Math.max(e.last, f.ts);
    if (f.error || (f.status !== null && f.status >= 400)) e.errors++;
  }
  return [...map.values()].sort((a, b) => b.last - a.last);
});

// Search with * or ? (glob, * also matches "/") or "re:" (regex) is matched against
// host+path and the full URL, like the capture filter. Otherwise substring search.
function patternMatcher(q: string): ((f: FlowSummary) => boolean) | null {
  let rx: RegExp;
  try {
    if (q.startsWith("re:")) {
      rx = new RegExp(q.slice(3), "i");
    } else if (/[*?]/.test(q)) {
      const src = q.replace(/[.+^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".");
      rx = new RegExp(`^${src}$`, "i");
    } else {
      return null;
    }
  } catch {
    return () => false; // invalid regex while typing
  }
  return (f) => {
    const hostPath = f.host + f.path;
    const url = `${f.scheme}://${f.host}${f.path}${f.query ? "?" + f.query : ""}`;
    // glob also matches the bare path, so "*/find/*/userdata" works without the host
    return rx.test(hostPath) || rx.test(url) || rx.test(f.path);
  };
}

// ---------- full-text search in the core (bodies + headers), debounced ----------
let ftTimer: ReturnType<typeof setTimeout> | null = null;
let ftSeq = 0;
/** Typing: debounce (restart the timer). New flows: throttle (keep a pending timer), otherwise
 * a steady stream of flows would postpone the search forever. */
export function scheduleFullText(ms = 300, throttle = false): void {
  if (ftTimer) {
    if (throttle) return;
    clearTimeout(ftTimer);
  }
  ftTimer = setTimeout(() => {
    ftTimer = null;
    runFullText();
  }, ms);
}
async function runFullText(): Promise<void> {
  const q = state.search.trim();
  const seq = ++ftSeq;
  if (!state.fullText || !q) {
    state.ftHits = new Map();
    state.ftError = "";
    return;
  }
  try {
    const r = await api.get<{ hits: Record<string, string[]> }>(
      `/api/flows/search?session_id=${state.viewSessionId}&q=${encodeURIComponent(q)}`,
    );
    if (seq !== ftSeq) return; // a newer search is on its way
    state.ftHits = new Map(Object.entries(r.hits).map(([k, v]) => [Number(k), v]));
    state.ftError = "";
  } catch (e) {
    if (seq === ftSeq) state.ftError = e instanceof Error ? e.message : String(e);
  }
}
watch(() => [state.search, state.fullText, state.viewSessionId], () => scheduleFullText());

export const visibleFlows = computed(() => {
  const raw = state.search.trim();
  const q = raw.toLowerCase();
  const match = raw ? patternMatcher(raw) : null;
  const ft = state.fullText ? state.ftHits : null;
  return state.flows.filter((f) => {
    if (state.endpointFilter && f.endpoint !== state.endpointFilter) return false;
    if (!q) return true;
    if (ft?.has(f.id)) return true;
    if (match) return match(f);
    return (
      f.path.toLowerCase().includes(q) ||
      f.host.toLowerCase().includes(q) ||
      f.query.toLowerCase().includes(q) ||
      (f.kind === "ws" && f.endpoint.toLowerCase().includes(q)) ||
      String(f.status ?? "").includes(q) ||
      String(f.id) === q
    );
  });
});

// ---------- simple dialogs (window.prompt/confirm are unreliable in WebViews) ----------
export const dialog = reactive({
  open: false,
  text: "",
  input: null as string | null,
  resolve: null as null | ((v: string | boolean | null) => void),
});

function ask(text: string, input: string | null): Promise<string | boolean | null> {
  return new Promise((resolve) => Object.assign(dialog, { open: true, text, input, resolve }));
}

export async function askConfirm(text: string): Promise<boolean> {
  return (await ask(text, null)) === true;
}

export async function askText(text: string, value = ""): Promise<string | null> {
  const r = await ask(text, value);
  return typeof r === "string" ? r : null;
}

export function closeDialog(ok: boolean): void {
  const r = dialog.resolve;
  dialog.open = false;
  dialog.resolve = null;
  r?.(ok ? (dialog.input !== null ? dialog.input : true) : null);
}

/** Select the next/previous visible request (delta ±1) or first/last (±Infinity). */
export function moveSelection(delta: number): void {
  const list = visibleFlows.value;
  if (!list.length) return;
  const i = list.findIndex((f) => f.id === state.selectedId);
  const j = delta === Infinity ? list.length - 1 : delta === -Infinity ? 0 : i < 0 ? 0 : Math.max(0, Math.min(list.length - 1, i + delta));
  state.selectedId = list[j].id;
}

/** Resend a captured request unchanged (count copies at the same moment). */
export async function resendFlow(id: number, count = 1): Promise<void> {
  const r = await run(() => api.post<{ started: number }>(`/api/flows/${id}/resend`, { count }));
  if (r) toast(t("Sent {n}× – the requests appear in the list", { n: r.started }));
}

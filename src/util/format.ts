import { reactive } from "vue";
import { t } from "../i18n";

const pad = (n: number, w = 2) => String(n).padStart(w, "0");

// ---------- date/time display (settings ui.time_zone / date_format / show_ms) ----------
export type DateFormat = "iso" | "eu" | "us";
// reactive: components re-render when the settings change
export const timeOpts = reactive({ zone: "local", format: "iso" as DateFormat, ms: true });

const formatters = new Map<string, Intl.DateTimeFormat | null>();
function formatter(zone: string): Intl.DateTimeFormat | null {
  if (zone === "local") return null;
  if (!formatters.has(zone)) {
    try {
      formatters.set(zone, new Intl.DateTimeFormat("en-US", {
        timeZone: zone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", timeZoneName: "short",
      }));
    } catch {
      formatters.set(zone, null); // unknown zone -> local time
    }
  }
  return formatters.get(zone) ?? null;
}

export function isValidZone(zone: string): boolean {
  return zone === "local" || formatter(zone) !== null;
}

interface Parts { y: number; mo: number; d: number; h: number; mi: number; s: number; zone: string }
type TimeOpts = typeof timeOpts;
function parts(ms: number, o: TimeOpts = timeOpts): Parts {
  const f = formatter(o.zone);
  if (!f) {
    const d = new Date(ms);
    return { y: d.getFullYear(), mo: d.getMonth() + 1, d: d.getDate(), h: d.getHours(), mi: d.getMinutes(), s: d.getSeconds(), zone: "" };
  }
  const p: Record<string, string> = {};
  for (const x of f.formatToParts(new Date(ms))) p[x.type] = x.value;
  return { y: +p.year, mo: +p.month, d: +p.day, h: +p.hour % 24, mi: +p.minute, s: +p.second, zone: p.timeZoneName ?? "" };
}

function clock(p: Parts, ms: number, o: TimeOpts = timeOpts): string {
  const frac = o.ms ? "." + pad(((ms % 1000) + 1000) % 1000 | 0, 3) : "";
  if (o.format === "us") return `${pad(p.h % 12 || 12)}:${pad(p.mi)}:${pad(p.s)}${frac} ${p.h >= 12 ? "PM" : "AM"}`;
  return `${pad(p.h)}:${pad(p.mi)}:${pad(p.s)}${frac}`;
}

function date(p: Parts, o: TimeOpts = timeOpts): string {
  if (o.format === "eu") return `${pad(p.d)}.${pad(p.mo)}.${p.y}`;
  if (o.format === "us") return `${pad(p.mo)}/${pad(p.d)}/${p.y}`;
  return `${p.y}-${pad(p.mo)}-${pad(p.d)}`;
}

/** Date + time (+ zone name when not local). */
export function fmtDateTime(ms: number, o: TimeOpts = timeOpts): string {
  const p = parts(ms, o);
  return `${date(p, o)} ${clock(p, ms, o)}${p.zone ? " " + p.zone : ""}`;
}

/** Zone names for the settings (IANA list where the WebView provides it). */
export function zoneNames(): string[] {
  const intl = Intl as unknown as { supportedValuesOf?: (k: string) => string[] };
  try {
    return ["local", "UTC", ...(intl.supportedValuesOf?.("timeZone") ?? [])];
  } catch {
    return ["local", "UTC"];
  }
}

/** Time only (request list). */
export function fmtTime(tsSec: number): string {
  const ms = tsSec * 1000;
  return clock(parts(ms), ms);
}

export function fmtDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  const a = Math.abs(ms);
  const sign = ms < 0 ? "−" : "";
  if (a < 1000) return `${sign}${a.toFixed(a < 10 ? 1 : 0)} ms`;
  if (a < 60_000) return `${sign}${(a / 1000).toFixed(2)} s`;
  if (a < 3_600_000) return `${sign}${Math.floor(a / 60_000)} min ${Math.round((a % 60_000) / 1000)} s`;
  if (a < 86_400_000) return `${sign}${Math.floor(a / 3_600_000)} h ${Math.round((a % 3_600_000) / 60_000)} min`;
  return `${sign}${(a / 86_400_000).toFixed(1)} d`;
}

export function fmtRelative(ms: number): string {
  const diff = ms - Date.now();
  const s = fmtDuration(Math.abs(diff));
  return diff <= 0 ? t("{d} ago", { d: s }) : t("in {d}", { d: s });
}

export function fmtBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return "–";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(2)} MB`;
}

export function statusClass(status: number | null, error: string | null): string {
  if (error) return "st-err";
  if (status === null) return "st-pending";
  if (status >= 500) return "st-err";
  if (status >= 400) return "st-warn";
  if (status >= 300) return "st-redir";
  return "st-ok";
}

// CSS class for a method label ("WS↑"/"WS↓" share one class)
export function methodClass(method: string): string {
  return method.startsWith("WS") ? "m-WS" : "m-" + method;
}

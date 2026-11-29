import { t } from "../i18n";

const pad = (n: number, w = 2) => String(n).padStart(w, "0");

export function fmtDateTime(ms: number): string {
  const d = new Date(ms);
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ` +
    `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`
  );
}

export function fmtTime(tsSec: number): string {
  const d = new Date(tsSec * 1000);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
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

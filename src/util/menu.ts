// Global right-click menu (one at a time) + clipboard helper.
import { reactive } from "vue";
import { t } from "../i18n";
import { toast } from "../state";

export interface MenuItem {
  label: string;
  action: () => unknown;
  hint?: string; // shown dimmed on the right (e.g. a preview of the value)
}

export const menu = reactive({ open: false, x: 0, y: 0, items: [] as MenuItem[] });

export function openMenu(e: MouseEvent, items: MenuItem[]): void {
  e.preventDefault();
  e.stopPropagation();
  Object.assign(menu, { open: true, x: e.clientX, y: e.clientY, items });
}

export function closeMenu(): void {
  menu.open = false;
}

export async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // fallback for WebViews without clipboard permission
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
  }
  toast(t("Copied ({n} characters)", { n: text.length }), "info", 2000);
}

/** JSONPath-style path: $.items[0].name, $["x-y"] */
export function jsonPath(parts: (string | number)[]): string {
  let p = "$";
  for (const k of parts) {
    if (typeof k === "number") p += `[${k}]`;
    else if (/^[A-Za-z_$][\w$]*$/.test(k)) p += `.${k}`;
    else p += `[${JSON.stringify(k)}]`;
  }
  return p;
}

/** Value as text: strings without quotes, everything else as (pretty) JSON. */
export function valueText(v: unknown): string {
  if (typeof v === "string") return v;
  if (v === undefined) return "";
  return typeof v === "object" && v !== null ? JSON.stringify(v, null, 2) : String(v);
}

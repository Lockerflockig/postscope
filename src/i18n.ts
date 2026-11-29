// UI language. Source texts are English; de.ts maps English -> German.
// t("Text {n}", { n: 3 }) fills {placeholders}. Missing translations fall back to English.
import { reactive } from "vue";
import { de } from "./i18n/de";

export type Lang = "en" | "de";
const LANG_KEY = "postscope.lang";

function initial(): Lang {
  const v = localStorage.getItem(LANG_KEY);
  return v === "de" || v === "en" ? v : "en";
}

export const i18n = reactive({ lang: initial() });
document.documentElement.lang = i18n.lang;

export function setLang(lang: Lang): void {
  i18n.lang = lang;
  localStorage.setItem(LANG_KEY, lang);
  document.documentElement.lang = lang;
}

export function t(key: string, params?: Record<string, string | number>): string {
  let s = i18n.lang === "de" ? (de[key] ?? key) : key;
  if (params) s = s.replace(/\{(\w+)\}/g, (m, k: string) => (k in params ? String(params[k]) : m));
  return s;
}

/** Locale for number/date formatting. */
export function locale(): string {
  return i18n.lang === "de" ? "de-DE" : "en-GB";
}

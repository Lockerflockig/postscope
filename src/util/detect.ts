// Heuristics for unix timestamps and base64 images inside JSON values.

export interface TsInfo {
  ms: number;
  unit: "s" | "ms" | "µs" | "ns";
}

const S_MIN = 946684800; // 2000-01-01
const S_MAX = 4102444800; // 2100-01-01

export function detectTimestamp(v: unknown): TsInfo | null {
  let n: number;
  if (typeof v === "number") {
    if (!Number.isFinite(v) || v <= 0) return null;
    n = v;
  } else if (typeof v === "string") {
    if (!/^(\d{10}(\.\d{1,9})?|\d{13}|\d{16}|\d{19})$/.test(v)) return null;
    n = Number(v);
  } else {
    return null;
  }
  if (n >= S_MIN && n <= S_MAX) return { ms: n * 1000, unit: "s" };
  if (!Number.isInteger(n)) return null;
  if (n >= S_MIN * 1e3 && n <= S_MAX * 1e3) return { ms: n, unit: "ms" };
  if (n >= S_MIN * 1e6 && n <= S_MAX * 1e6) return { ms: n / 1e3, unit: "µs" };
  if (n >= S_MIN * 1e9 && n <= S_MAX * 1e9) return { ms: n / 1e6, unit: "ns" };
  return null;
}

export interface ImgInfo {
  src: string;
  mime: string;
  bytes: number;
}

const SIGNATURES: [string, string][] = [
  ["/9j/", "image/jpeg"],
  ["iVBORw0KGgo", "image/png"],
  ["R0lGODlh", "image/gif"],
  ["R0lGODdh", "image/gif"],
  ["UklGR", "image/webp"],
  ["PHN2Zy", "image/svg+xml"],
  ["Qk0", "image/bmp"],
  ["AAABAA", "image/x-icon"],
];

function approxBytes(b64: string): number {
  const pad = b64.endsWith("==") ? 2 : b64.endsWith("=") ? 1 : 0;
  return Math.floor((b64.length * 3) / 4) - pad;
}

export function detectImage(v: unknown): ImgInfo | null {
  if (typeof v !== "string" || v.length < 40) return null;
  const t = v.trim();
  let payload = t;
  if (t.startsWith("data:")) {
    const comma = t.indexOf(",");
    if (comma < 0) return null;
    const head = t.slice(5, comma);
    payload = t.slice(comma + 1);
    if (head.startsWith("image/") && head.includes("base64")) {
      return { src: t, mime: head.split(";")[0], bytes: approxBytes(payload) };
    }
    if (!head.includes("base64")) return null;
  }
  const b = payload.replace(/\s/g, "");
  // only test a prefix for speed; the signature lives at the start anyway
  if (!/^[A-Za-z0-9+/_-]+$/.test(b.slice(0, 256).replace(/=+$/, ""))) return null;
  const norm = b.replace(/-/g, "+").replace(/_/g, "/");
  for (const [sig, mime] of SIGNATURES) {
    if (norm.startsWith(sig)) {
      if (mime === "image/webp" && !norm.slice(8, 16).startsWith("V0VCU")) continue; // RIFF....WEBP
      if (norm.length < 64) return null;
      return { src: `data:${mime};base64,${norm}`, mime, bytes: approxBytes(norm) };
    }
  }
  return null;
}

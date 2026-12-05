// "Copy as curl" (POSIX shell quoting) for a captured request.
import { api, apiBase } from "../api";
import type { FlowDetail } from "../types";

// recalculated by curl, or HTTP/2 pseudo headers
const SKIP = new Set(["content-length", "host", "connection", "proxy-connection", "keep-alive", "transfer-encoding", "content-encoding"]);

export const shQuote = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;

export function flowUrl(f: FlowDetail): string {
  const defPort = (f.scheme === "https" && f.port === 443) || (f.scheme === "http" && f.port === 80);
  return `${f.scheme}://${f.host}${defPort ? "" : ":" + f.port}${f.path}${f.query ? "?" + f.query : ""}`;
}

/** body = decoded request body bytes (as stored by the core) */
export function toCurl(f: FlowDetail, body: Uint8Array | null): string {
  // one option per line
  // the method is quoted too: HTTP allows characters like ` $ | & in method names
  const parts = [(f.method !== "GET" || (body && body.length) ? `curl -X ${shQuote(f.method)} ` : "curl ") + shQuote(flowUrl(f))];
  let compressed = false;
  for (const [k, v] of f.req_headers) {
    const lk = k.toLowerCase();
    if (lk.startsWith(":") || SKIP.has(lk)) continue;
    if (lk === "accept-encoding") {
      compressed = true;
      continue;
    }
    parts.push("-H " + shQuote(`${k}: ${v}`));
  }
  if (compressed) parts.push("--compressed");
  if (body && body.length) {
    let text: string | null = null;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(body);
    } catch {
      text = null;
    }
    if (text !== null && !text.includes("\0")) parts.push("--data-raw " + shQuote(text));
    else parts.push("--data-binary @request-body.bin"); // binary: save the body via Download first
  }
  const cmd = parts.join(" \\\n  ");
  return f.req_truncated ? "# note: the request body was stored truncated\n" + cmd : cmd;
}

export async function curlForFlow(id: number): Promise<string> {
  const f = await api.get<FlowDetail>(`/api/flows/${id}`);
  let body: Uint8Array | null = null;
  if (f.req_size) {
    const r = await fetch(`${apiBase()}/api/flows/${id}/raw/request`);
    if (r.ok) body = new Uint8Array(await r.arrayBuffer());
  }
  return toCurl(f, body);
}

export async function rawText(id: number, part: "request" | "response"): Promise<string> {
  const r = await fetch(`${apiBase()}/api/flows/${id}/raw/${part}`);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return new TextDecoder().decode(await r.arrayBuffer());
}

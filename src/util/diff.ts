// Structural diff between two JSON values (arrays compared by index).

export type DiffNode =
  | { kind: "same"; value: unknown }
  | { kind: "added"; value: unknown }
  | { kind: "removed"; value: unknown }
  | { kind: "changed"; from: unknown; to: unknown }
  | { kind: "object" | "array"; children: [string, DiffNode][]; changes: number };

const isObj = (v: unknown): v is Record<string, unknown> =>
  typeof v === "object" && v !== null && !Array.isArray(v);

function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (typeof a !== typeof b || a === null || b === null || typeof a !== "object") return false;
  return JSON.stringify(a) === JSON.stringify(b);
}

export function diff(a: unknown, b: unknown): DiffNode {
  if (isObj(a) && isObj(b)) {
    const keys = [...Object.keys(b)];
    for (const k of Object.keys(a)) if (!(k in b)) keys.push(k);
    const children: [string, DiffNode][] = keys.map((k) => {
      if (!(k in a)) return [k, { kind: "added", value: b[k] }];
      if (!(k in b)) return [k, { kind: "removed", value: a[k] }];
      return [k, diff(a[k], b[k])];
    });
    return { kind: "object", children, changes: countChanges(children) };
  }
  if (Array.isArray(a) && Array.isArray(b)) {
    const len = Math.max(a.length, b.length);
    const children: [string, DiffNode][] = [];
    for (let i = 0; i < len; i++) {
      if (i >= a.length) children.push([String(i), { kind: "added", value: b[i] }]);
      else if (i >= b.length) children.push([String(i), { kind: "removed", value: a[i] }]);
      else children.push([String(i), diff(a[i], b[i])]);
    }
    return { kind: "array", children, changes: countChanges(children) };
  }
  if (deepEqual(a, b)) return { kind: "same", value: b };
  return { kind: "changed", from: a, to: b };
}

function countChanges(children: [string, DiffNode][]): number {
  let n = 0;
  for (const [, c] of children) {
    if (c.kind === "object" || c.kind === "array") n += c.changes;
    else if (c.kind !== "same") n += 1;
  }
  return n;
}

export function totalChanges(node: DiffNode): number {
  if (node.kind === "object" || node.kind === "array") return node.changes;
  return node.kind === "same" ? 0 : 1;
}

/** Comparable value for a body view: structured data where possible, else text. */
export function comparable(body: { kind: string; data?: unknown; text?: string; base64?: string } | undefined): unknown {
  if (!body) return undefined;
  if (body.data !== undefined) return body.data;
  if (body.text !== undefined) return body.text;
  if (body.base64 !== undefined) return `<binär ${body.base64.length} b64-Zeichen>`;
  return `<${body.kind}>`;
}

export function headersToObject(h: [string, string][]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of h) {
    const key = k.toLowerCase();
    out[key] = key in out ? `${out[key]}, ${v}` : v;
  }
  return out;
}

// ---------- line diff for text bodies ----------
export interface LineOp {
  op: "same" | "added" | "removed";
  text: string;
  a: number | null; // line number left (1-based)
  b: number | null; // line number right
}

const MAX_LCS_CELLS = 4_000_000; // ~2000x2000 lines; beyond that fall back to a cheap diff

/** Line diff via LCS (common prefix/suffix trimmed first). */
export function lineDiff(left: string, right: string): LineOp[] {
  const a = left.split(/\r?\n/);
  const b = right.split(/\r?\n/);
  let pre = 0;
  while (pre < a.length && pre < b.length && a[pre] === b[pre]) pre++;
  let suf = 0;
  while (suf < a.length - pre && suf < b.length - pre && a[a.length - 1 - suf] === b[b.length - 1 - suf]) suf++;
  const am = a.slice(pre, a.length - suf);
  const bm = b.slice(pre, b.length - suf);

  const ops: LineOp[] = [];
  for (let i = 0; i < pre; i++) ops.push({ op: "same", text: a[i], a: i + 1, b: i + 1 });

  if (am.length * bm.length > MAX_LCS_CELLS) {
    am.forEach((t, i) => ops.push({ op: "removed", text: t, a: pre + i + 1, b: null }));
    bm.forEach((t, j) => ops.push({ op: "added", text: t, a: null, b: pre + j + 1 }));
  } else {
    const n = am.length;
    const m = bm.length;
    const w = m + 1;
    const dp = new Uint32Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--)
      for (let j = m - 1; j >= 0; j--)
        dp[i * w + j] = am[i] === bm[j] ? dp[(i + 1) * w + j + 1] + 1 : Math.max(dp[(i + 1) * w + j], dp[i * w + j + 1]);
    let i = 0;
    let j = 0;
    while (i < n || j < m) {
      if (i < n && j < m && am[i] === bm[j]) {
        ops.push({ op: "same", text: am[i], a: pre + i + 1, b: pre + j + 1 });
        i++;
        j++;
      } else if (i < n && (j >= m || dp[(i + 1) * w + j] >= dp[i * w + j + 1])) {
        ops.push({ op: "removed", text: am[i], a: pre + i + 1, b: null });
        i++;
      } else {
        ops.push({ op: "added", text: bm[j], a: null, b: pre + j + 1 });
        j++;
      }
    }
  }
  for (let k = 0; k < suf; k++) {
    const ia = a.length - suf + k;
    const ib = b.length - suf + k;
    ops.push({ op: "same", text: a[ia], a: ia + 1, b: ib + 1 });
  }
  return ops;
}

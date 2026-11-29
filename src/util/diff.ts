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

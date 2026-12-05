"""Export selected flows as a report: HTML (self-contained, images embedded), Markdown or JSON.

Everything is rendered in the core so masking and diffs are identical in every format.
PDF: open the HTML export in a browser and print to PDF (the HTML has print styles).
"""
from __future__ import annotations

import html
import json
from typing import Any

from .timefmt import fmt_ts, now_str
from .bodies import body_view
from .store import Store
from .i18n import language, tr

DEFAULT_FIELDS = {
    "req_headers": True,
    "req_body": True,
    "resp_headers": True,
    "resp_body": True,
    "timings": True,
    "diff_prev": True,
    "rules": True,
    "comments": True,
}
MAX_TEXT = 200_000  # chars per body in the report; longer bodies are cut


# ---------- data ----------
def _mask_headers(headers: list[list[str]], mask: set[str] | None) -> list[list[str]]:
    if not mask:
        return headers
    masked = "•••• (" + tr("masked") + ")"
    return [[k, masked if k.lower() in mask else v] for k, v in headers]


def _body(raw: bytes | None, ctype: str, truncated: bool) -> dict:
    v = body_view(raw, ctype or "", truncated)
    if v["kind"] in ("json", "form", "multipart"):
        # pretty-printed for reading (the raw text stays available via the app)
        v["text"] = json.dumps(v["data"], ensure_ascii=False, indent=2)
    if "text" in v and len(v["text"]) > MAX_TEXT:
        v["text"] = v["text"][:MAX_TEXT] + "\n… " + tr("(truncated)")
        v["cut"] = True
    return v


def _diff(a: Any, b: Any, path: str = "") -> list[dict]:
    """Flat structural diff: [{path, kind: added|removed|changed, from, to}]."""
    if isinstance(a, dict) and isinstance(b, dict):
        out: list[dict] = []
        for k in list(b.keys()) + [k for k in a if k not in b]:
            p = f"{path}.{k}" if path else str(k)
            if k not in a:
                out.append({"path": p, "kind": "added", "to": b[k]})
            elif k not in b:
                out.append({"path": p, "kind": "removed", "from": a[k]})
            else:
                out += _diff(a[k], b[k], p)
        return out
    if isinstance(a, list) and isinstance(b, list):
        out = []
        for i in range(max(len(a), len(b))):
            p = f"{path}[{i}]"
            if i >= len(a):
                out.append({"path": p, "kind": "added", "to": b[i]})
            elif i >= len(b):
                out.append({"path": p, "kind": "removed", "from": a[i]})
            else:
                out += _diff(a[i], b[i], p)
        return out
    if a != b:
        return [{"path": path or tr("(whole body)"), "kind": "changed", "from": a, "to": b}]
    return []


def _comparable(v: dict) -> Any:
    if "data" in v:
        return v["data"]
    if "text" in v:
        return v["text"]
    return f"<{v['kind']}>"


PHASE_LABELS = (("blocked", "PostScope"), ("connect", "connect"), ("tls", "TLS"), ("upload", "upload"),
                ("wait", "waiting"), ("download", "download"))


def phases_text(p: dict | None) -> str:
    if not p:
        return ""
    parts = [f"{tr(label)} {p[k]:.0f} ms" for k, label in PHASE_LABELS if p.get(k) is not None]
    if p.get("reused"):
        parts.insert(0, tr("connection reused"))
    return " · ".join(parts)


def _default_port(f: dict) -> bool:
    return (f["scheme"] in ("https", "wss") and f["port"] == 443) or (f["scheme"] in ("http", "ws") and f["port"] == 80)


def collect(store: Store, flow_ids: list[int], fields: dict, mask: set[str] | None, ui: dict | None = None) -> list[dict]:
    items = []
    for fid in flow_ids:
        f = store.get_flow(fid)
        if not f:
            continue
        item: dict[str, Any] = {
            "id": f["id"],
            "kind": f["kind"],
            "method": f["method"],
            "url": f"{f['scheme']}://{f['host']}{'' if _default_port(f) else ':' + str(f['port'])}{f['path']}"
            + (f"?{f['query']}" if f["query"] else ""),
            "endpoint": f["endpoint"],
            "time": fmt_ts(f["ts"], ui),
            "status": f["status"],
            "reason": f["reason"],
            "error": f["error"],
        }
        if fields.get("timings"):
            item["timings"] = {
                "duration_ms": f["duration_ms"],
                "dt_prev_ms": f["dt_prev_ms"],
                "req_size": f["req_size"],
                "resp_size": f["resp_size"],
                "phases": f.get("timings"),
            }
        if fields.get("rules") and f["rules"]:
            item["rules"] = f["rules"]
        if fields.get("comments") and f.get("comment"):
            item["comment"] = f["comment"]
        if fields.get("req_headers"):
            item["req_headers"] = _mask_headers(f["req_headers"], mask)
        if fields.get("resp_headers") and f["kind"] != "ws":
            item["resp_headers"] = _mask_headers(f["resp_headers"], mask)
        req_body = _body(f["req_body"], f["req_ctype"], bool(f["req_truncated"]))
        if fields.get("req_body"):
            item["req_body"] = req_body
        if fields.get("resp_body") and f["kind"] != "ws" and f["status"] is not None:
            item["resp_body"] = _body(f["resp_body"], f["resp_ctype"] or "", bool(f["resp_truncated"]))
        if fields.get("diff_prev") and f["prev_id"]:
            p = store.get_flow(f["prev_id"])
            if p:
                prev_body = _body(p["req_body"], p["req_ctype"], bool(p["req_truncated"]))
                item["diff_prev"] = {"prev_id": p["id"], "changes": _diff(_comparable(prev_body), _comparable(req_body))}
        items.append(item)
    return items


# ---------- rendering ----------
def _short(v: Any, n: int = 300) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n] + " …"


def _md_fence(text: str, lang: str = "") -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}{lang}\n{text}\n{fence}"


def render_markdown(title: str, comment: str, items: list[dict], meta: dict) -> str:
    out = [f"# {title}", "", "_" + tr("Created {created} with PostScope {version} · {n} requests", created=meta["created"], version=meta["version"], n=len(items)) + "_", ""]
    if comment:
        out += [comment, ""]
    for it in items:
        status = it["error"] or (f"{it['status']} {it['reason'] or ''}".strip() if it["status"] is not None else "–")
        out += [f"## #{it['id']} {it['method']} {it['url']}", "", f"- {tr('Time')}: {it['time']}", f"- {tr('Status')}: {status}"]
        if t := it.get("timings"):
            out.append(f"- {tr('Duration')}: {t['duration_ms']:.0f} ms" if t["duration_ms"] is not None else f"- {tr('Duration')}: –")
            if t["dt_prev_ms"] is not None:
                out.append(f"- {tr('Δt to previous')}: {t['dt_prev_ms']:.0f} ms")
            if ph := phases_text(t.get("phases")):
                out.append(f"- {tr('Phases')}: {ph}")
        if it.get("rules"):
            out.append(f"- {tr('Rules')}: {', '.join(it['rules'])}")
        out.append("")
        if it.get("comment"):
            out += [f"> {line}" for line in it["comment"].splitlines()] + [""]
        for key, label in (("req_headers", tr("Request headers")), ("resp_headers", tr("Response headers"))):
            if it.get(key):
                out += [f"**{label}**", "", f"| {tr('Header')} | {tr('Value')} |", "|---|---|"]
                out += ["| {} | {} |".format(k, str(v).replace("|", r"\|")) for k, v in it[key]]
                out.append("")
        for key, label in (("req_body", tr("Request body") if it["kind"] != "ws" else tr("Message")), ("resp_body", tr("Response body"))):
            b = it.get(key)
            if not b:
                continue
            out.append(f"**{label}** ({b.get('ctype') or '–'})")
            out.append("")
            if "text" in b:
                out += [_md_fence(b["text"], "json" if b["kind"] == "json" else ""), ""]
            elif b["kind"] == "image":
                out += [f"![{label}](data:{b['ctype']};base64,{b['base64']})", ""]
            else:
                out += [f"_{b['kind']}_", ""]
        if d := it.get("diff_prev"):
            out += ["**" + tr("Changes to previous #{id} ({n})", id=d["prev_id"], n=len(d["changes"])) + "**", ""]
            for c in d["changes"]:
                if c["kind"] == "changed":
                    out.append(f"- `{c['path']}`: {_short(c['from'])} → {_short(c['to'])}")
                elif c["kind"] == "added":
                    out.append(f"- `{c['path']}`: {tr('new')} {_short(c['to'])}")
                else:
                    out.append(f"- `{c['path']}`: {tr('removed')} {_short(c['from'])}")
            out.append("")
        out += ["---", ""]
    return "\n".join(out)


_CSS = """
body{font:14px/1.5 system-ui,sans-serif;margin:24px auto;max-width:1100px;padding:0 16px;color:#1d2330}
h1{margin-bottom:4px}.meta{color:#667;margin-bottom:16px}
.req{border:1px solid #d5d9e2;border-radius:8px;padding:12px 16px;margin:16px 0;break-inside:avoid-page}
.req h2{font-size:16px;margin:0 0 6px;word-break:break-all}.m{font-family:ui-monospace,monospace;color:#2563eb}
.facts{color:#556;font-size:13px;display:flex;flex-wrap:wrap;gap:4px 16px}
.ok{color:#15803d}.warn{color:#b45309}.err{color:#b91c1c}
.comment{background:#fff8e1;border-left:3px solid #f0b400;padding:6px 10px;margin:8px 0;white-space:pre-wrap}
table{border-collapse:collapse;width:100%;font:12px ui-monospace,monospace;margin:4px 0 8px}
td{border-top:1px solid #eceef3;padding:2px 6px;vertical-align:top;word-break:break-all}td:first-child{width:28%;color:#334}
pre{background:#f5f6f9;border-radius:6px;padding:8px 10px;font:12px/1.45 ui-monospace,monospace;white-space:pre-wrap;word-break:break-all;margin:4px 0 8px}
h3{font-size:13px;margin:10px 0 2px;color:#334}img{max-width:100%;border:1px solid #ddd}
.diff li{font:12px ui-monospace,monospace}.add{color:#15803d}.rem{color:#b91c1c}.chg{color:#b45309}
@media print{body{margin:0}.req{border-color:#bbb}}
"""


def render_html(title: str, comment: str, items: list[dict], meta: dict) -> str:
    e = html.escape
    out = [f"<!doctype html><html lang='{language()}'><head><meta charset='utf-8'><title>{e(title)}</title><style>{_CSS}</style></head><body>",
           f"<h1>{e(title)}</h1><div class='meta'>" + e(tr("Created {created} with PostScope {version} · {n} requests", created=meta["created"], version=meta["version"], n=len(items))) + "</div>"]
    if comment:
        out.append(f"<div class='comment'>{e(comment)}</div>")
    for it in items:
        st = it["status"]
        cls = "err" if it["error"] or (st or 0) >= 500 else "warn" if (st or 0) >= 400 else "ok"
        status = it["error"] or (f"{st} {it['reason'] or ''}" if st is not None else "–")
        out.append(f"<div class='req'><h2><span class='m'>{e(it['method'])}</span> {e(it['url'])}</h2><div class='facts'>"
                   f"<span>#{it['id']}</span><span>{e(it['time'])}</span><span class='{cls}'>{e(status)}</span>")
        if t := it.get("timings"):
            if t["duration_ms"] is not None:
                out.append(f"<span>{e(tr('Duration'))} {t['duration_ms']:.0f} ms</span>")
            if t["dt_prev_ms"] is not None:
                out.append(f"<span>{e(tr('Δt to previous'))} {t['dt_prev_ms']:.0f} ms</span>")
            if ph := phases_text(t.get("phases")):
                out.append(f"<span>{e(ph)}</span>")
        if it.get("rules"):
            out.append(f"<span class='warn'>⚑ {e(', '.join(it['rules']))}</span>")
        out.append("</div>")
        if it.get("comment"):
            out.append(f"<div class='comment'>{e(it['comment'])}</div>")
        for key, label in (("req_headers", tr("Request headers")), ("resp_headers", tr("Response headers"))):
            if it.get(key):
                rows = "".join(f"<tr><td>{e(k)}</td><td>{e(str(v))}</td></tr>" for k, v in it[key])
                out.append(f"<h3>{label}</h3><table>{rows}</table>")
        for key, label in (("req_body", tr("Request body") if it["kind"] != "ws" else tr("Message")), ("resp_body", tr("Response body"))):
            b = it.get(key)
            if not b:
                continue
            out.append(f"<h3>{label} <small>{e(b.get('ctype') or '')}</small></h3>")
            if b["kind"] == "image":
                out.append(f"<img src='data:{e(b['ctype'])};base64,{b['base64']}'>")
            elif "text" in b:
                out.append(f"<pre>{e(b['text'])}</pre>")
            elif b["kind"] == "binary":
                out.append("<pre>" + e(tr("binary, {n} B (base64, start)", n=b["size"])) + "\n" + e(b["base64"][:2000]) + "</pre>")
            else:
                out.append(f"<pre>{e(b['kind'])}</pre>")
        if d := it.get("diff_prev"):
            lis = []
            for c in d["changes"]:
                if c["kind"] == "changed":
                    lis.append(f"<li class='chg'>~ {e(c['path'])}: {e(_short(c['from']))} → {e(_short(c['to']))}</li>")
                elif c["kind"] == "added":
                    lis.append(f"<li class='add'>+ {e(c['path'])}: {e(_short(c['to']))}</li>")
                else:
                    lis.append(f"<li class='rem'>− {e(c['path'])}: {e(_short(c['from']))}</li>")
            out.append("<h3>" + e(tr("Changes to previous #{id} ({n})", id=d["prev_id"], n=len(d["changes"]))) + "</h3><ul class='diff'>" + ("".join(lis) or f"<li>{e(tr('none'))}</li>") + "</ul>")
        out.append("</div>")
    out.append("</body></html>")
    return "".join(out)


def render_json(title: str, comment: str, items: list[dict], meta: dict) -> str:
    return json.dumps({"title": title, "comment": comment, **meta, "requests": items}, ensure_ascii=False, indent=2, default=str)


RENDERERS = {
    "html": (render_html, "text/html; charset=utf-8", "html"),
    "md": (render_markdown, "text/markdown; charset=utf-8", "md"),
    "json": (render_json, "application/json", "json"),
}


def export(store: Store, version: str, flow_ids: list[int], fmt: str, title: str, comment: str,
           fields: dict | None, mask: set[str] | None, ui: dict | None = None) -> tuple[bytes, str, str]:
    """Returns (content, media type, file extension)."""
    render, media, ext = RENDERERS[fmt]
    items = collect(store, flow_ids, {**DEFAULT_FIELDS, **(fields or {})}, mask, ui)
    meta = {"created": now_str(ui), "version": version}
    return render(title or tr("PostScope report"), comment or "", items, meta).encode("utf-8"), media, ext


"""SQLite storage for sessions and captured flows."""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created REAL NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS flows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    method TEXT NOT NULL,
    scheme TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    path TEXT NOT NULL,
    query TEXT NOT NULL DEFAULT '',
    endpoint TEXT NOT NULL,
    http_version TEXT DEFAULT '',
    req_headers TEXT NOT NULL,
    req_ctype TEXT DEFAULT '',
    req_body BLOB,
    req_size INTEGER DEFAULT 0,
    req_truncated INTEGER DEFAULT 0,
    status INTEGER,
    reason TEXT,
    resp_headers TEXT,
    resp_ctype TEXT DEFAULT '',
    resp_body BLOB,
    resp_size INTEGER,
    resp_truncated INTEGER DEFAULT 0,
    resp_ts REAL,
    duration_ms REAL,
    error TEXT,
    prev_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_flows_session ON flows(session_id, ts);
CREATE INDEX IF NOT EXISTS idx_flows_endpoint ON flows(endpoint, ts);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    methods TEXT NOT NULL DEFAULT '[]',
    pattern TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL,
    action TEXT NOT NULL,
    params TEXT NOT NULL DEFAULT '{}'
);
-- fixed comparison reference per endpoint
CREATE TABLE IF NOT EXISTS baselines (
    endpoint TEXT PRIMARY KEY,
    flow_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS automation_scripts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    steps TEXT NOT NULL DEFAULT '[]',
    settings TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS automation_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    script_id INTEGER NOT NULL REFERENCES automation_scripts(id) ON DELETE CASCADE,
    started REAL NOT NULL,
    finished REAL,
    config TEXT NOT NULL DEFAULT '{}',
    results TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'running'
);
"""

SUMMARY_COLS = (
    "id, session_id, ts, method, scheme, host, port, path, query, endpoint, "
    "req_ctype, req_size, status, reason, resp_ctype, resp_size, duration_ms, error, prev_id, kind, rules, comment, client"
)


class Store:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        self._migrate()
        self.db.commit()
        self.current_session_id = self._init_current_session()

    def _migrate(self) -> None:
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(flows)").fetchall()}
        if "req_fp" not in cols:
            self.db.execute("ALTER TABLE flows ADD COLUMN req_fp TEXT")
        if "kind" not in cols:
            self.db.execute("ALTER TABLE flows ADD COLUMN kind TEXT NOT NULL DEFAULT 'http'")
        if "ws_conn" not in cols:
            # mitmproxy flow id of the WebSocket connection a message belongs to
            self.db.execute("ALTER TABLE flows ADD COLUMN ws_conn TEXT")
        if "rules" not in cols:
            # JSON list of rule names (+ detail) that changed this flow
            self.db.execute("ALTER TABLE flows ADD COLUMN rules TEXT")
        rcols = {r["name"] for r in self.db.execute("PRAGMA table_info(rules)").fetchall()}
        if "max_hits" not in rcols:
            # rule switches itself off after this many hits (0 = unlimited)
            self.db.execute("ALTER TABLE rules ADD COLUMN max_hits INTEGER NOT NULL DEFAULT 0")
            self.db.execute("ALTER TABLE rules ADD COLUMN hits INTEGER NOT NULL DEFAULT 0")
        if "comment" not in cols:
            # free text note per request (shown in detail view, exported in reports)
            self.db.execute("ALTER TABLE flows ADD COLUMN comment TEXT")
        if "original" not in cols:
            # JSON {request?: {...}, response?: {...}}: unedited parts of intercepted+edited flows
            self.db.execute("ALTER TABLE flows ADD COLUMN original TEXT")
        if "client" not in cols:
            # IP of the device that sent the request (other devices in LAN mode)
            self.db.execute("ALTER TABLE flows ADD COLUMN client TEXT")
        if "timings" not in cols:
            # JSON phases in ms: connect, tls, upload, wait, download, reused (see capture.timings)
            self.db.execute("ALTER TABLE flows ADD COLUMN timings TEXT")

    # ---------- automation ----------
    @staticmethod
    def _script_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["steps"] = json.loads(d["steps"] or "[]")
        d["settings"] = json.loads(d["settings"] or "{}")
        return d

    def list_scripts(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM automation_scripts ORDER BY updated DESC").fetchall()
        return [self._script_row(r) for r in rows]

    def get_script(self, sid: int) -> dict | None:
        r = self.db.execute("SELECT * FROM automation_scripts WHERE id=?", (sid,)).fetchone()
        return self._script_row(r) if r else None

    def save_script(self, name: str, steps: list, settings: dict, sid: int | None = None) -> int:
        now = time.time()
        if sid is None:
            cur = self.db.execute(
                "INSERT INTO automation_scripts(name, created, updated, steps, settings) VALUES(?,?,?,?,?)",
                (name, now, now, json.dumps(steps), json.dumps(settings)))
            sid = cur.lastrowid
        else:
            cur = self.db.execute("UPDATE automation_scripts SET name=?, updated=?, steps=?, settings=? WHERE id=?",
                                  (name, now, json.dumps(steps), json.dumps(settings), sid))
            if cur.rowcount == 0:
                raise KeyError(sid)
        self.db.commit()
        return sid

    def delete_script(self, sid: int) -> None:
        self.db.execute("DELETE FROM automation_runs WHERE script_id=?", (sid,))
        self.db.execute("DELETE FROM automation_scripts WHERE id=?", (sid,))
        self.db.commit()

    def create_run(self, script_id: int, config: dict) -> int:
        cur = self.db.execute("INSERT INTO automation_runs(script_id, started, config) VALUES(?,?,?)",
                              (script_id, time.time(), json.dumps(config)))
        self.db.commit()
        return cur.lastrowid

    def update_run(self, rid: int, results: list, status: str, finished: bool = False) -> None:
        self.db.execute("UPDATE automation_runs SET results=?, status=?, finished=? WHERE id=?",
                        (json.dumps(results), status, time.time() if finished else None, rid))
        self.db.commit()

    def list_runs(self, script_id: int, limit: int = 20) -> list[dict]:
        rows = self.db.execute("SELECT * FROM automation_runs WHERE script_id=? ORDER BY started DESC LIMIT ?",
                               (script_id, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["config"] = json.loads(d["config"] or "{}")
            d["results"] = json.loads(d["results"] or "[]")
            out.append(d)
        return out

    # ---------- rules ----------
    @staticmethod
    def _rule_row(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["enabled"] = bool(d["enabled"])
        d["methods"] = json.loads(d["methods"] or "[]")
        d["params"] = json.loads(d["params"] or "{}")
        return d

    def list_rules(self) -> list[dict]:
        rows = self.db.execute("SELECT * FROM rules ORDER BY position, id").fetchall()
        return [self._rule_row(r) for r in rows]

    def save_rule(self, rule: dict, rid: int | None = None) -> int:
        # saving (incl. switching on again) resets the hit counter
        vals = (rule["name"], int(rule["enabled"]), json.dumps(rule["methods"]), rule["pattern"],
                rule["phase"], rule["action"], json.dumps(rule["params"]), int(rule.get("max_hits") or 0))
        if rid is None:
            pos = self.db.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM rules").fetchone()[0]
            cur = self.db.execute(
                "INSERT INTO rules(name, enabled, methods, pattern, phase, action, params, max_hits, hits, position) "
                "VALUES(?,?,?,?,?,?,?,?,0,?)", (*vals, pos))
            rid = cur.lastrowid
        else:
            cur = self.db.execute(
                "UPDATE rules SET name=?, enabled=?, methods=?, pattern=?, phase=?, action=?, params=?, max_hits=?, hits=0 "
                "WHERE id=?", (*vals, rid))
            if cur.rowcount == 0:
                raise KeyError(rid)
        self.db.commit()
        return rid

    def record_rule_hit(self, rid: int, hits: int, disable: bool) -> None:
        self.db.execute("UPDATE rules SET hits=?, enabled=CASE WHEN ? THEN 0 ELSE enabled END WHERE id=?",
                        (hits, int(disable), rid))
        self.db.commit()

    def delete_rule(self, rid: int) -> None:
        self.db.execute("DELETE FROM rules WHERE id=?", (rid,))
        self.db.commit()

    def order_rules(self, ids: list[int]) -> None:
        self.db.executemany("UPDATE rules SET position=? WHERE id=?", [(i, rid) for i, rid in enumerate(ids)])
        self.db.commit()

    def set_comment(self, fid: int, comment: str) -> None:
        self.db.execute("UPDATE flows SET comment=? WHERE id=?", (comment.strip() or None, fid))
        self.db.commit()

    def set_flow_meta(self, fid: int, applied: list[str] | None, original: dict | None) -> None:
        self.db.execute(
            "UPDATE flows SET rules=?, original=? WHERE id=?",
            (json.dumps(applied) if applied else None, json.dumps(original) if original else None, fid),
        )
        self.db.commit()

    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.db.commit()

    # ---------- fingerprints (repeat detection) ----------
    def refresh_fingerprints(self, opts: dict, force: bool = False) -> bool:
        """Recompute all request fingerprints when the repeat options changed. Returns True if done."""
        from .fingerprint import fingerprint, options_key

        key = options_key(opts)
        if not force and self.get_meta("fp_options") == key:
            missing = self.db.execute("SELECT 1 FROM flows WHERE req_fp IS NULL LIMIT 1").fetchone()
            if not missing:
                return False
        rows = self.db.execute("SELECT id, req_body, req_ctype, query FROM flows").fetchall()
        self.db.executemany(
            "UPDATE flows SET req_fp=? WHERE id=?",
            [(fingerprint(r["req_body"], r["req_ctype"], r["query"], opts), r["id"]) for r in rows],
        )
        self.db.commit()
        self.set_meta("fp_options", key)
        return True

    # ---------- sessions ----------
    def _init_current_session(self) -> int:
        row = self.db.execute("SELECT value FROM meta WHERE key='current_session'").fetchone()
        if row:
            sid = int(row["value"])
            if self.db.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
                return sid
        return self.create_session(None)

    def create_session(self, name: str | None) -> int:
        now = time.time()
        if not name:
            name = "Session " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        cur = self.db.execute("INSERT INTO sessions(name, created) VALUES(?, ?)", (name, now))
        self.db.commit()
        self.set_current_session(cur.lastrowid)
        return cur.lastrowid

    def set_current_session(self, sid: int) -> None:
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES('current_session', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(sid),),
        )
        self.db.commit()
        self.current_session_id = sid

    def list_sessions(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT s.id, s.name, s.created, s.note, COUNT(f.id) AS flow_count "
            "FROM sessions s LEFT JOIN flows f ON f.session_id = s.id "
            "GROUP BY s.id ORDER BY s.created DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def rename_session(self, sid: int, name: str | None, note: str | None) -> None:
        if name is not None:
            self.db.execute("UPDATE sessions SET name=? WHERE id=?", (name, sid))
        if note is not None:
            self.db.execute("UPDATE sessions SET note=? WHERE id=?", (note, sid))
        self.db.commit()

    def delete_session(self, sid: int) -> None:
        self.db.execute("DELETE FROM flows WHERE session_id=?", (sid,))
        self.db.execute("DELETE FROM sessions WHERE id=?", (sid,))
        self._drop_stale_baselines()
        self.db.commit()
        if sid == self.current_session_id:
            row = self.db.execute("SELECT id FROM sessions ORDER BY created DESC LIMIT 1").fetchone()
            if row:
                self.set_current_session(row["id"])
            else:
                self.create_session(None)

    # ---------- flows ----------
    def insert_request(self, data: dict[str, Any]) -> dict:
        sid = self.current_session_id
        prev = self.db.execute(
            "SELECT id FROM flows WHERE session_id=? AND endpoint=? ORDER BY ts DESC, id DESC LIMIT 1",
            (sid, data["endpoint"]),
        ).fetchone()
        cur = self.db.execute(
            "INSERT INTO flows(session_id, ts, method, scheme, host, port, path, query, endpoint, "
            "http_version, req_headers, req_ctype, req_body, req_size, req_truncated, prev_id, req_fp, "
            "kind, ws_conn, resp_headers, client) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                data["ts"],
                data["method"],
                data["scheme"],
                data["host"],
                data["port"],
                data["path"],
                data["query"],
                data["endpoint"],
                data["http_version"],
                json.dumps(data["headers"]),
                data["ctype"],
                data["body"],
                data["size"],
                int(data["truncated"]),
                prev["id"] if prev else None,
                data.get("fp"),
                data.get("kind", "http"),
                data.get("ws_conn"),
                json.dumps(data["resp_headers"]) if data.get("resp_headers") is not None else None,
                data.get("client"),
            ),
        )
        self.db.commit()
        return self.get_summary(cur.lastrowid)

    def update_response(self, fid: int, data: dict[str, Any]) -> dict | None:
        self.db.execute(
            "UPDATE flows SET status=?, reason=?, resp_headers=?, resp_ctype=?, resp_body=?, "
            "resp_size=?, resp_truncated=?, resp_ts=?, duration_ms=? WHERE id=?",
            (
                data["status"],
                data["reason"],
                json.dumps(data["headers"]),
                data["ctype"],
                data["body"],
                data["size"],
                int(data["truncated"]),
                data["ts"],
                data["duration_ms"],
                fid,
            ),
        )
        self.db.commit()
        return self.get_summary(fid)

    def update_request_extra(self, fid: int, headers: list | None = None, http_version: str | None = None) -> None:
        """Direct mode: the headers actually sent (incl. cookies) and the protocol arrive later."""
        if headers is not None:
            self.db.execute("UPDATE flows SET req_headers=? WHERE id=?", (json.dumps(headers), fid))
        if http_version:
            self.db.execute("UPDATE flows SET http_version=? WHERE id=?", (http_version, fid))
        self.db.commit()

    def set_timings(self, fid: int, timings: dict | None) -> None:
        if timings:
            self.db.execute("UPDATE flows SET timings=? WHERE id=?", (json.dumps(timings), fid))
            self.db.commit()

    def update_error(self, fid: int, error: str) -> dict | None:
        self.db.execute("UPDATE flows SET error=? WHERE id=?", (error, fid))
        self.db.commit()
        return self.get_summary(fid)

    def get_summary(self, fid: int) -> dict | None:
        rows = self.list_flows(ids=[fid])
        return rows[0] if rows else None

    # ---------- full-text search (bodies, headers, query) ----------
    SEARCH_FIELDS = ("req_body", "resp_body", "req_headers", "resp_headers", "query")

    def search_flows(self, session_id: int, q: str, limit: int = 50000) -> dict[int, list[str]]:
        """Flow id -> fields containing q. Plain text = case-insensitive substring (SQL LIKE),
        "re:<regex>" = Python regular expression (case-insensitive)."""
        q = q.strip()
        if not q:
            return {}
        cols = ", ".join(f"CAST({c} AS TEXT) AS {c}" for c in self.SEARCH_FIELDS)
        if q.startswith("re:"):
            rx = re.compile(q[3:], re.IGNORECASE)  # re.error -> caller
            out: dict[int, list[str]] = {}
            for r in self.db.execute(f"SELECT id, {cols} FROM flows WHERE session_id=? ORDER BY id", (session_id,)):
                hit = [c for c in self.SEARCH_FIELDS if r[c] and rx.search(r[c])]
                if hit:
                    out[r["id"]] = hit
                    if len(out) >= limit:
                        break
            return out
        # "!" as LIKE escape character (no backslash quoting headaches)
        like = "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        flags = ", ".join(f"(CAST({c} AS TEXT) LIKE ? ESCAPE '!') AS {c}" for c in self.SEARCH_FIELDS)
        sql = (f"SELECT * FROM (SELECT id, {flags} FROM flows WHERE session_id=?) "
               f"WHERE {' OR '.join(self.SEARCH_FIELDS)} ORDER BY id LIMIT ?")
        args = [like] * len(self.SEARCH_FIELDS) + [session_id, limit]
        return {r["id"]: [c for c in self.SEARCH_FIELDS if r[c]] for r in self.db.execute(sql, args)}

    def list_flows(self, session_id: int | None = None, ids: list[int] | None = None, limit: int = 50000) -> list[dict]:
        cols = ", ".join(f"f.{c.strip()}" for c in SUMMARY_COLS.split(","))
        sql = (
            f"SELECT {cols}, p.ts AS prev_ts, "
            "(f.req_fp IS NOT NULL AND f.req_fp = p.req_fp) AS repeat, "
            "(f.id IN (SELECT flow_id FROM baselines)) AS is_baseline "
            "FROM flows f LEFT JOIN flows p ON p.id = f.prev_id"
        )
        args: list[Any] = []
        if ids is not None:
            sql += f" WHERE f.id IN ({','.join('?' * len(ids))})"
            args.extend(ids)
        else:
            sql += " WHERE f.session_id=?"
            args.append(session_id if session_id is not None else self.current_session_id)
        # newest `limit` flows, returned oldest first
        sql += " ORDER BY f.ts DESC, f.id DESC LIMIT ?"
        args.append(limit)
        out = []
        for r in reversed(self.db.execute(sql, args).fetchall()):
            d = dict(r)
            prev_ts = d.pop("prev_ts")
            d["dt_prev_ms"] = (d["ts"] - prev_ts) * 1000 if prev_ts is not None else None
            d["repeat"] = bool(d["repeat"])
            d["is_baseline"] = bool(d["is_baseline"])
            d["rules"] = json.loads(d["rules"]) if d["rules"] else []
            out.append(d)
        return out

    def get_flow(self, fid: int) -> dict | None:
        r = self.db.execute("SELECT * FROM flows WHERE id=?", (fid,)).fetchone()
        if not r:
            return None
        d = dict(r)
        d["req_headers"] = json.loads(d["req_headers"]) if d["req_headers"] else []
        d["resp_headers"] = json.loads(d["resp_headers"]) if d["resp_headers"] else []
        d["rules"] = json.loads(d["rules"]) if d["rules"] else []
        d["original"] = json.loads(d["original"]) if d["original"] else None
        d["timings"] = json.loads(d["timings"]) if d.get("timings") else None
        b = self.db.execute("SELECT flow_id FROM baselines WHERE endpoint=?", (d["endpoint"],)).fetchone()
        d["baseline_id"] = b["flow_id"] if b else None
        if d["prev_id"]:
            p = self.db.execute("SELECT ts FROM flows WHERE id=?", (d["prev_id"],)).fetchone()
            d["dt_prev_ms"] = (d["ts"] - p["ts"]) * 1000 if p else None
        else:
            d["dt_prev_ms"] = None
        return d

    def clear_session(self, sid: int) -> None:
        self.db.execute("DELETE FROM flows WHERE session_id=?", (sid,))
        self._drop_stale_baselines()
        self.db.commit()

    # ---------- baselines ----------
    def set_baseline(self, fid: int) -> None:
        f = self.db.execute("SELECT endpoint FROM flows WHERE id=?", (fid,)).fetchone()
        if not f:
            raise KeyError(fid)
        self.db.execute("INSERT INTO baselines(endpoint, flow_id) VALUES(?, ?) "
                        "ON CONFLICT(endpoint) DO UPDATE SET flow_id=excluded.flow_id", (f["endpoint"], fid))
        self.db.commit()

    def clear_baseline(self, fid: int) -> None:
        self.db.execute("DELETE FROM baselines WHERE flow_id=?", (fid,))
        self.db.commit()

    def _drop_stale_baselines(self) -> None:
        self.db.execute("DELETE FROM baselines WHERE flow_id NOT IN (SELECT id FROM flows)")

    def endpoint_history(self, endpoint: str, before_ts: float, limit: int = 50) -> list[dict]:
        """Requests of the same endpoint across all sessions (for comparisons with older sessions)."""
        rows = self.db.execute(
            "SELECT f.id, f.session_id, f.ts, f.status, s.name AS session_name FROM flows f "
            "JOIN sessions s ON s.id = f.session_id WHERE f.endpoint=? AND f.ts<? "
            "ORDER BY f.ts DESC LIMIT ?",
            (endpoint, before_ts, limit),
        ).fetchall()
        return [dict(r) for r in rows]

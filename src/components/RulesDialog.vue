<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { askConfirm, run, state } from "../state";
import type { Rule, RuleAction } from "../types";

// labels/hints are English source texts, translated in the template via t()
const ACTIONS: { value: RuleAction; label: string; hint: string }[] = [
  { value: "intercept", label: "Hold", hint: "Hold the request or response, edit it in the \"Held\" window, then release or drop it. Timeout: Settings → Intercept timeout." },
  { value: "block", label: "Block", hint: "Cut the connection, the browser sees a network error. The server doesn't get the request." },
  { value: "respond", label: "Own response", hint: "Answer directly from PostScope, the server doesn't get the request." },
  { value: "delay", label: "Delay", hint: "Hold the request before forwarding it or the response before delivering it." },
  { value: "bandwidth", label: "Bandwidth", hint: "Simulate a slow line: the body is held back for size ÷ rate and then delivered in one piece. For real progressive loading: \"Network: …\" at the top; for a single slow server on Linux: Packet sim → Single hosts." },
  { value: "fail", label: "Failure rate", hint: "Some of the requests fail (randomly)." },
  { value: "drop_response", label: "Drop response", hint: "The server gets and processes the request, but its response never reaches the browser (e.g. a POST without OK). Disconnect immediately or hang until a timeout." },
  { value: "truncate", label: "Truncate response", hint: "The response body is cut off: as an aborted download (network error in the browser) or as a complete but shorter response." },
  { value: "cut_upload", label: "Cut upload", hint: "Dead zone in the middle of the upload: the server gets the headers (with the full Content-Length) and only part of the body, then the connection goes silent and is cut. The note on the request says what the server did meanwhile." },
  { value: "network_switch", label: "Network switch", hint: "Like switching from Wi-Fi to mobile data: the response of the matching request is lost, every open connection (keep-alive, WebSockets, all hosts) is cut, the network is gone for a moment and may come back with another latency." },
  { value: "headers", label: "Headers", hint: "Set, replace or remove headers of the request or the response." },
  { value: "replace", label: "Find & replace", hint: "Replace text (or a regular expression) in the request or response body, or in the request URL." },
  { value: "redirect", label: "Redirect host", hint: "Send the request to another server (e.g. production → staging). Path and query stay; later rules still match the original URL." },
];
const DEFAULTS: Record<RuleAction, Rule["params"]> = {
  intercept: {},
  block: { retry: "allow" },
  respond: { status: 200, headers: "Content-Type: application/json", body: "{}" },
  delay: { ms: 1000, jitter_ms: 0 },
  bandwidth: { kbs: 50 },
  fail: { percent: 50, mode: "kill", status: 503, retry: "allow", burst_len: 0 },
  drop_response: { percent: 100, mode: "kill", hang_s: 120, outage_s: 0, retry: "error", burst_len: 0, outage_mode: "silent", outage_scope: "host" },
  truncate: { mode: "percent", value: 50, abort: true },
  headers: { lines: "" },
  replace: { find: "", replace: "", regex: false, target: "body" },
  redirect: { target: "", keep_host: false },
  cut_upload: { mode: "percent", value: 50, hang_s: 15, outage_s: 15, retry: "error", outage_mode: "silent", outage_scope: "host" },
  network_switch: { offline_s: 2, browser_offline: true, after_latency_ms: -1 },
};
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"];

const editing = ref<Rule | null>(null);
const actionInfo = computed(() => ACTIONS.find((a) => a.value === editing.value?.action));

function newRule() {
  editing.value = { name: "", enabled: true, methods: [], pattern: "", phase: "request", action: "block", params: { ...DEFAULTS.block }, max_hits: 0 };
}

function edit(r: Rule) {
  const copy: Rule = JSON.parse(JSON.stringify(r));
  // rules saved before outage modes existed run with connection errors (core default)
  if ("outage_s" in copy.params && !("outage_mode" in copy.params)) copy.params.outage_mode = "reset";
  if (copy.action === "truncate" && !("abort" in copy.params)) copy.params.abort = false; // saved before the abort mode
  copy.params = { ...DEFAULTS[copy.action], ...copy.params }; // rules saved before a param existed
  editing.value = copy;
}

function outageSummary(p: Rule["params"]): string {
  if (!Number(p.outage_s)) return "";
  const kind =
    p.outage_mode === "silent" ? t("silent outage {s} s", { s: p.outage_s })
    : p.outage_mode === "offline" ? t("flight mode {s} s", { s: p.outage_s })
    : t("outage {s} s", { s: p.outage_s });
  return " + " + kind + (p.outage_scope === "all" ? " " + t("(all hosts)") : "");
}

// actions that cut the connection: Chromium may then silently resend the request, even several times
const cutsConnection = computed(() => {
  const e = editing.value;
  if (!e) return false;
  return ["block", "drop_response", "cut_upload"].includes(e.action) || (e.action === "fail" && e.params.mode !== "status");
});

function setAction(a: RuleAction) {
  if (!editing.value) return;
  editing.value.action = a;
  editing.value.params = { ...DEFAULTS[a] };
  editing.value.phase = ["truncate", "bandwidth", "drop_response", "network_switch"].includes(a) ? "response" : "request";
}

function setReplaceTarget(v: string) {
  const r = editing.value!;
  if (v === "url") {
    r.params.target = "url";
    r.phase = "request";
  } else {
    r.params.target = "body";
    r.phase = v as "request" | "response";
  }
}

function toggleMethod(m: string) {
  const r = editing.value!;
  const i = r.methods.indexOf(m);
  if (i >= 0) r.methods.splice(i, 1);
  else r.methods.push(m);
}

async function save() {
  const r = editing.value;
  if (!r) return;
  const res = await run(() =>
    r.id ? api.put<{ rules: Rule[] }>(`/api/rules/${r.id}`, r) : api.post<{ rules: Rule[] }>("/api/rules", r),
  );
  if (res) {
    state.rules = res.rules;
    editing.value = null;
  }
}

async function toggle(r: Rule) {
  const res = await run(() => api.put<{ rules: Rule[] }>(`/api/rules/${r.id}`, { ...r, enabled: !r.enabled }));
  if (res) state.rules = res.rules;
}

async function remove(r: Rule) {
  if (!(await askConfirm(t("Delete rule \"{name}\"?", { name: r.name })))) return;
  const res = await run(() => api.del<{ rules: Rule[] }>(`/api/rules/${r.id}`));
  if (res) state.rules = res.rules;
}

async function move(i: number, d: number) {
  const ids = state.rules.map((r) => r.id!);
  const j = i + d;
  if (j < 0 || j >= ids.length) return;
  [ids[i], ids[j]] = [ids[j], ids[i]];
  const res = await run(() => api.post<{ rules: Rule[] }>("/api/rules/order", { ids }));
  if (res) state.rules = res.rules;
}

function summary(r: Rule): string {
  const p = r.params;
  const part = r.phase === "response" ? "Response" : "Request";
  const what: Record<RuleAction, string> = {
    intercept: t("hold {part}", { part }),
    block: t("cut connection"),
    respond: t("response {status}", { status: p.status }),
    delay: `${part} +${p.ms} ms${Number(p.jitter_ms) ? ` (+0–${p.jitter_ms})` : ""}`,
    bandwidth: `${r.phase === "response" ? "Download" : "Upload"} ${p.kbs} KB/s`,
    fail: `${p.percent} % ${p.mode === "status" ? "Status " + p.status : t("disconnect")}` + (Number(p.burst_len) > 1 ? " " + t("(in phases of {n})", { n: p.burst_len }) : ""),
    drop_response:
      (Number(p.percent) < 100 ? `${p.percent} % ` + (Number(p.burst_len) > 1 ? t("(in phases of {n})", { n: p.burst_len }) + " " : "") : "") +
      (p.mode === "hang" ? t("response hangs {s} s", { s: p.hang_s }) : t("response dropped")) +
      outageSummary(p),
    truncate: (p.mode === "percent" ? t("to {v} %", { v: p.value }) : t("after {v} B", { v: p.value })) + (p.abort ? ", " + t("then cut") : ""),
    headers: `${part}: ` + String(p.lines || "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean).join(", "),
    replace: `${p.target === "url" ? "URL" : part}: "${p.find}" → "${p.replace}"${p.regex ? " (re)" : ""}`,
    redirect: `→ ${p.target}`,
    cut_upload:
      t("upload cut at {v}", { v: p.mode === "percent" ? `${p.value} %` : `${p.value} B` }) +
      ", " + t("hangs {s} s", { s: p.hang_s }) +
      outageSummary(p),
    network_switch:
      t("network switch") +
      (Number(p.offline_s) ? ", " + t("offline {s} s", { s: p.offline_s }) + (p.browser_offline ? " " + t("(browser too)") : "") : "") +
      (Number(p.after_latency_ms) >= 0 ? ", " + t("then {ms} ms", { ms: p.after_latency_ms }) : ""),
  };
  const methods = r.methods.length ? r.methods.join(",") : t("all");
  const hits = r.max_hits
    ? " · " + t("{hits}/{max} triggered", { hits: r.hits ?? 0, max: r.max_hits }) + (r.enabled ? "" : " (" + t("off") + ")")
    : r.hits
      ? " · " + t("{hits}× triggered", { hits: r.hits })
      : "";
  return `${what[r.action]} · ${methods} · ${r.pattern || t("all URLs")}${hits}`;
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showRules = false">
    <div class="modal wide">
      <h2>{{ t("Rules") }}</h2>
      <p v-if="state.settings?.browser.mode === 'direct'" class="st-err small-info">
        {{ t("Direct mode: rules act on the test browser through DevTools. Not possible there: WebSocket messages (held or cut), cutting open connections (network switch and outages only hit new requests), headers Chrome adds itself (cookies, Accept-Language), keeping the Host header, and the first part of an aborted download.") }}
      </p>
      <p class="dim small-info">
        {{ t("Rules apply to all traffic of the test browser, independent of the capture filter, and are applied from top to bottom. Captured requests show ⚑ in the list when a rule applied. WebSocket messages are not affected yet.") }}
      </p>

      <div class="rules">
        <div v-for="(r, i) in state.rules" :key="r.id" class="rule" :class="{ off: !r.enabled }">
          <input type="checkbox" :checked="r.enabled" :title="t('on/off')" @change="toggle(r)" />
          <div class="rule-main" @click="edit(r)">
            <div class="rule-name">{{ r.name }}</div>
            <div class="dim mono small-info">{{ summary(r) }}</div>
          </div>
          <button class="small" :title="t('up')" :disabled="i === 0" @click="move(i, -1)">↑</button>
          <button class="small" :title="t('down')" :disabled="i === state.rules.length - 1" @click="move(i, 1)">↓</button>
          <button class="small" :title="t('edit')" @click="edit(r)">✎</button>
          <button class="small" :title="t('delete')" @click="remove(r)">🗑</button>
        </div>
        <div v-if="!state.rules.length" class="empty">{{ t("No rules yet.") }}</div>
      </div>
      <button v-if="!editing" @click="newRule">＋ {{ t("New rule") }}</button>

      <fieldset v-if="editing">
        <legend>{{ editing.id ? t("Edit rule") : t("New rule") }}</legend>
        <div class="field">
          <span>{{ t("Name") }}</span>
          <input v-model="editing.name" :placeholder="t('e.g. slow login')" />
        </div>
        <div class="field">
          <span>{{ t("Action") }}</span>
          <div class="chips">
            <label v-for="a in ACTIONS" :key="a.value" class="chip" :class="{ on: editing.action === a.value }">
              <input type="radio" :checked="editing.action === a.value" @change="setAction(a.value)" />{{ t(a.label) }}
            </label>
          </div>
          <small>{{ actionInfo ? t(actionInfo.hint) : "" }}</small>
        </div>
        <div class="field">
          <span>{{ t("URL pattern") }}</span>
          <input v-model="editing.pattern" :placeholder="t('empty = all · /api/login · *.example.com/api/* · re:^https://…')" />
        </div>
        <div class="field">
          <span>{{ t("Methods (none = all)") }}</span>
          <div class="chips">
            <label v-for="m in METHODS" :key="m" class="chip" :class="{ on: editing.methods.includes(m) }">
              <input type="checkbox" :checked="editing.methods.includes(m)" @change="toggleMethod(m)" />{{ m }}
            </label>
          </div>
        </div>

        <template v-if="editing.action === 'intercept'">
          <div class="field inline">
            <span>{{ t("What to hold") }}</span>
            <select v-model="editing.phase">
              <option value="request">{{ t("Request (before it goes to the server)") }}</option>
              <option value="response">{{ t("Response (before it goes to the browser)") }}</option>
            </select>
          </div>
        </template>
        <template v-else-if="editing.action === 'respond'">
          <div class="field inline"><span>Status</span><input v-model.number="editing.params.status" type="number" min="100" max="599" /></div>
          <div class="field"><span>{{ t("Headers (one per line)") }}</span><textarea v-model="editing.params.headers" rows="2" /></div>
          <div class="field"><span>Body</span><textarea v-model="editing.params.body" rows="5" /></div>
        </template>
        <template v-else-if="editing.action === 'delay'">
          <div class="field inline">
            <span>{{ t("What to delay") }}</span>
            <select v-model="editing.phase">
              <option value="request">{{ t("Request (before forwarding)") }}</option>
              <option value="response">{{ t("Response (before delivering)") }}</option>
            </select>
          </div>
          <div class="field inline"><span>{{ t("Delay (ms)") }}</span><input v-model.number="editing.params.ms" type="number" min="0" /></div>
          <div class="field inline"><span>{{ t("+ random up to (ms)") }}</span><input v-model.number="editing.params.jitter_ms" type="number" min="0" /></div>
        </template>
        <template v-else-if="editing.action === 'bandwidth'">
          <div class="field inline">
            <span>{{ t("Direction") }}</span>
            <select v-model="editing.phase">
              <option value="response">Download (Response)</option>
              <option value="request">Upload (Request)</option>
            </select>
          </div>
          <div class="field inline"><span>{{ t("Rate (KB/s)") }}</span><input v-model.number="editing.params.kbs" type="number" min="1" /></div>
        </template>
        <template v-else-if="editing.action === 'fail'">
          <div class="field inline"><span>{{ t("Share (%)") }}</span><input v-model.number="editing.params.percent" type="number" min="0" max="100" /></div>
          <div class="field inline"><span>{{ t("In phases of (requests)") }}</span><input v-model.number="editing.params.burst_len" type="number" min="0" step="1" /></div>
          <small>{{ t("0 = each request on its own. Otherwise failures come in bad phases of about this many requests in a row, like on a real bad link; the share stays the same.") }}</small>
          <div class="field inline">
            <span>{{ t("Type") }}</span>
            <select v-model="editing.params.mode">
              <option value="kill">{{ t("Cut connection") }}</option>
              <option value="status">{{ t("HTTP status") }}</option>
            </select>
          </div>
          <div v-if="editing.params.mode === 'status'" class="field inline">
            <span>Status</span><input v-model.number="editing.params.status" type="number" min="100" max="599" />
          </div>
        </template>
        <template v-else-if="editing.action === 'drop_response'">
          <div class="field inline"><span>{{ t("Share (%)") }}</span><input v-model.number="editing.params.percent" type="number" min="0" max="100" /></div>
          <div v-if="Number(editing.params.percent) < 100" class="field inline"><span>{{ t("In phases of (requests)") }}</span><input v-model.number="editing.params.burst_len" type="number" min="0" step="1" /></div>
          <small v-if="Number(editing.params.percent) < 100">{{ t("0 = each request on its own. Otherwise failures come in bad phases of about this many requests in a row, like on a real bad link; the share stays the same.") }}</small>
          <div class="field inline">
            <span>{{ t("Type") }}</span>
            <select v-model="editing.params.mode">
              <option value="kill">{{ t("disconnect immediately (connection error)") }}</option>
              <option value="hang">{{ t("hang (no response, timeout)") }}</option>
            </select>
          </div>
          <div v-if="editing.params.mode === 'hang'" class="field inline">
            <span>{{ t("Then disconnect after (s)") }}</span><input v-model.number="editing.params.hang_s" type="number" min="1" />
          </div>
          <div class="field inline">
            <span>{{ t("Outage at the same time (s)") }}</span><input v-model.number="editing.params.outage_s" type="number" min="0" />
          </div>
          <small>{{ t("0 = only this response.") }}</small>
        </template>
        <template v-else-if="editing.action === 'headers'">
          <div class="field inline">
            <span>{{ t("Change headers of the") }}</span>
            <select v-model="editing.phase">
              <option value="request">{{ t("Request (before it goes to the server)") }}</option>
              <option value="response">{{ t("Response (before it goes to the browser)") }}</option>
            </select>
          </div>
          <div class="field">
            <span>{{ t("One per line: \"Name: value\" sets or replaces, \"-Name\" removes") }}</span>
            <textarea v-model="editing.params.lines" rows="4" class="mono" spellcheck="false" placeholder="X-Debug: 1&#10;-Cookie" />
          </div>
        </template>
        <template v-else-if="editing.action === 'replace'">
          <div class="field inline">
            <span>{{ t("Where") }}</span>
            <select :value="editing.params.target === 'url' ? 'url' : editing.phase"
              @change="setReplaceTarget(($event.target as HTMLSelectElement).value)">
              <option value="request">{{ t("Request body") }}</option>
              <option value="response">{{ t("Response body") }}</option>
              <option value="url">{{ t("Request URL") }}</option>
            </select>
          </div>
          <div class="field"><span>{{ t("Find") }}</span><input v-model="editing.params.find" class="mono" /></div>
          <div class="field"><span>{{ t("Replace with") }}</span><input v-model="editing.params.replace" class="mono" /></div>
          <label class="check"><input v-model="editing.params.regex" type="checkbox" /> {{ t("Regular expression (Python syntax, \\1 for groups)") }}</label>
          <small>{{ t("Bodies are replaced as decoded text (gzip etc. is handled); binary bodies are skipped.") }}</small>
        </template>
        <template v-else-if="editing.action === 'redirect'">
          <div class="field"><span>{{ t("Target") }}</span><input v-model.trim="editing.params.target" class="mono" placeholder="https://staging.example.com" /></div>
          <small>{{ t("Scheme, host and port are replaced; an optional path in the target is put in front of the original path.") }}</small>
          <label class="check"><input v-model="editing.params.keep_host" type="checkbox" /> {{ t("Keep the original Host header (for servers with virtual hosts)") }}</label>
        </template>
        <template v-else-if="editing.action === 'cut_upload'">
          <div class="field inline">
            <span>{{ t("Send to the server") }}</span>
            <select v-model="editing.params.mode">
              <option value="percent">{{ t("a percentage of the body") }}</option>
              <option value="bytes">{{ t("the first bytes of the body") }}</option>
            </select>
            <input v-model.number="editing.params.value" type="number" min="0" />
          </div>
          <small>{{ t("0 = only the headers. The server always sees the full Content-Length, so it waits for the rest.") }}</small>
          <div class="field inline">
            <span>{{ t("Dead zone (s)") }}</span><input v-model.number="editing.params.hang_s" type="number" min="0" />
          </div>
          <small>{{ t("For this long neither the app nor the server get anything; then both connections are cut.") }}</small>
          <div class="field inline">
            <span>{{ t("Outage at the same time (s)") }}</span><input v-model.number="editing.params.outage_s" type="number" min="0" />
          </div>
          <small>{{ t("0 = only this request.") }}</small>
        </template>
        <template v-else-if="editing.action === 'network_switch'">
          <small>{{ t("Triggers when the response of a matching request arrives: the server has processed the request, the app never gets the answer.") }}</small>
          <div class="field inline">
            <span>{{ t("No network for (s)") }}</span><input v-model.number="editing.params.offline_s" type="number" min="0" step="0.5" />
          </div>
          <small>{{ t("Meanwhile new requests to all hosts fail at once. 0 = the new network is there right away.") }}</small>
          <label class="check"><input v-model="editing.params.browser_offline" type="checkbox" /> {{ t("Test browser offline meanwhile (navigator.onLine, offline/online events; Chromium started by PostScope)") }}</label>
          <div class="field inline">
            <span>{{ t("Latency afterwards (ms)") }}</span><input v-model.number="editing.params.after_latency_ms" type="number" min="-1" />
          </div>
          <small>{{ t("-1 = unchanged. Otherwise the running packet simulation profile (or the Chromium throttling) gets this latency, e.g. 40 → 150 for Wi-Fi → LTE.") }}</small>
        </template>
        <template v-else-if="editing.action === 'block'">
          <small>{{ t("The browser sees a connection error.") }}</small>
        </template>
        <template v-else-if="editing.action === 'truncate'">
          <div class="field inline">
            <span>{{ t("Truncate") }}</span>
            <select v-model="editing.params.mode">
              <option value="percent">{{ t("to a percentage of the length") }}</option>
              <option value="bytes">{{ t("after bytes") }}</option>
            </select>
            <input v-model.number="editing.params.value" type="number" min="0" />
          </div>
          <label class="check"><input v-model="editing.params.abort" type="checkbox" /> {{ t("Abort the download (cut the connection)") }}</label>
          <small>{{ editing.params.abort
            ? t("The full length is announced, the first part is sent, then the connection is cut: the browser sees a network error (ERR_CONTENT_LENGTH_MISMATCH), like a download breaking off.")
            : t("The browser gets a complete, shorter response (Content-Length adjusted).") }}</small>
        </template>
        <template v-if="['drop_response', 'cut_upload'].includes(editing.action) && Number(editing.params.outage_s) > 0">
          <div class="field inline">
            <span>{{ t("Outage type") }}</span>
            <select v-model="editing.params.outage_mode">
              <option value="silent">{{ t("dead zone: everything hangs") }}</option>
              <option value="reset">{{ t("connection errors at once") }}</option>
              <option value="offline">{{ t("flight mode: browser offline") }}</option>
            </select>
          </div>
          <small>{{ editing.params.outage_mode === "reset"
            ? t("New requests fail at once and open WebSockets are cut, like WiFi switched off. The app usually shows its network warning right away.")
            : editing.params.outage_mode === "offline"
              ? t("Like connection errors, and the test browser itself goes offline for the duration: navigator.onLine is false, the page gets the offline and online events. Needs Chromium started by PostScope.")
              : t("New requests, responses and WebSocket messages hang until the outage is over and then go on, like in a real dead zone. Tests the app's own timeouts and heartbeats.") }}</small>
          <div class="field inline">
            <span>{{ t("Outage affects") }}</span>
            <select v-model="editing.params.outage_scope">
              <option value="host">{{ t("this host") }}</option>
              <option value="all">{{ t("all hosts (CDN, auth, analytics too)") }}</option>
            </select>
          </div>
        </template>
        <template v-if="cutsConnection">
          <div class="field inline">
            <span>{{ t("Browser retry") }}</span>
            <select v-model="editing.params.retry">
              <option value="error">{{ t("cut as well: the error reaches the app") }}</option>
              <option value="allow">{{ t("let it through (like a reset in a real network)") }}</option>
            </select>
          </div>
          <small>{{ t("After a cut connection Chromium often sends the request again silently (also a POST, sometimes several times), and the app then sees success. Retries are marked on the request either way.") }}</small>
        </template>

        <div class="field inline">
          <span>{{ t("Trigger only N times") }}</span>
          <input v-model.number="editing.max_hits" type="number" min="0" />
        </div>
        <small>{{ t("0 = always. Otherwise the rule switches itself off after N hits, e.g. 1: only the first request loses its response, the retry goes through. Saving or switching it on resets the counter.") }}</small>

        <div class="modal-actions">
          <button @click="editing = null">{{ t("Cancel") }}</button>
          <button class="primary" @click="save">{{ t("Save") }}</button>
        </div>
      </fieldset>

      <div class="modal-actions">
        <button @click="state.showRules = false">{{ t("Close") }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { askConfirm, run, state } from "../state";
import type { Rule, RuleAction } from "../types";

const ACTIONS: { value: RuleAction; label: string; hint: string }[] = [
  { value: "intercept", label: "Anhalten", hint: "Request oder Response anhalten, im Fenster „Angehalten“ bearbeiten, dann freigeben oder verwerfen. Timeout: Einstellungen → Intercept-Timeout." },
  { value: "block", label: "Blockieren", hint: "Verbindung trennen, der Browser sieht einen Netzwerkfehler. Der Server bekommt den Request nicht." },
  { value: "respond", label: "Eigene Antwort", hint: "Antwort direkt aus PostScope, der Server bekommt den Request nicht." },
  { value: "delay", label: "Verzögern", hint: "Request vor dem Weiterleiten oder Response vor dem Ausliefern anhalten." },
  { value: "bandwidth", label: "Bandbreite", hint: "Langsame Leitung simulieren: Body wird Größe ÷ Rate zurückgehalten und dann am Stück geliefert. Für echtes, progressives Laden: „Netz: …“ oben (Chromium)." },
  { value: "fail", label: "Ausfallrate", hint: "Ein Teil der Requests schlägt fehl (zufällig)." },
  { value: "drop_response", label: "Antwort verwerfen", hint: "Der Server bekommt und verarbeitet den Request, seine Antwort kommt aber nie beim Browser an (z. B. POST ohne OK). Sofort trennen oder bis zum Timeout hängen lassen." },
  { value: "truncate", label: "Response kürzen", hint: "Body der Response wird abgeschnitten (Content-Length passt zur gekürzten Länge)." },
];
const DEFAULTS: Record<RuleAction, Record<string, string | number>> = {
  intercept: {},
  block: {},
  respond: { status: 200, headers: "Content-Type: application/json", body: "{}" },
  delay: { ms: 1000, jitter_ms: 0 },
  bandwidth: { kbs: 50 },
  fail: { percent: 50, mode: "kill", status: 503 },
  drop_response: { percent: 100, mode: "kill", hang_s: 120 },
  truncate: { mode: "percent", value: 50 },
};
const METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"];

const editing = ref<Rule | null>(null);
const actionInfo = computed(() => ACTIONS.find((a) => a.value === editing.value?.action));

function newRule() {
  editing.value = { name: "", enabled: true, methods: [], pattern: "", phase: "request", action: "block", params: {} };
}

function edit(r: Rule) {
  editing.value = JSON.parse(JSON.stringify(r));
}

function setAction(a: RuleAction) {
  if (!editing.value) return;
  editing.value.action = a;
  editing.value.params = { ...DEFAULTS[a] };
  editing.value.phase = ["truncate", "bandwidth", "drop_response"].includes(a) ? "response" : "request";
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
  if (!(await askConfirm(`Regel „${r.name}“ löschen?`))) return;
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
  const what: Record<RuleAction, string> = {
    intercept: `${r.phase === "response" ? "Response" : "Request"} anhalten`,
    block: "Verbindung trennen",
    respond: `Antwort ${p.status}`,
    delay: `${r.phase === "response" ? "Response" : "Request"} +${p.ms} ms${Number(p.jitter_ms) ? ` (+0–${p.jitter_ms})` : ""}`,
    bandwidth: `${r.phase === "response" ? "Download" : "Upload"} ${p.kbs} KB/s`,
    fail: `${p.percent} % ${p.mode === "status" ? "Status " + p.status : "trennen"}`,
    drop_response: `${Number(p.percent) < 100 ? p.percent + " % " : ""}Antwort ${p.mode === "hang" ? `hängt ${p.hang_s} s` : "verworfen"}`,
    truncate: p.mode === "percent" ? `auf ${p.value} %` : `nach ${p.value} B`,
  };
  const methods = r.methods.length ? r.methods.join(",") : "alle";
  return `${what[r.action]} · ${methods} · ${r.pattern || "alle URLs"}`;
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showRules = false">
    <div class="modal wide">
      <h2>Regeln</h2>
      <p class="dim small-info">
        Regeln gelten für allen Verkehr des Testbrowsers, unabhängig vom Mitschnitt-Filter, und werden von oben nach unten
        angewendet. Mitgeschnittene Requests zeigen in der Liste ⚑, wenn eine Regel gegriffen hat. WebSocket-Nachrichten
        sind noch nicht betroffen.
      </p>

      <div class="rules">
        <div v-for="(r, i) in state.rules" :key="r.id" class="rule" :class="{ off: !r.enabled }">
          <input type="checkbox" :checked="r.enabled" title="an/aus" @change="toggle(r)" />
          <div class="rule-main" @click="edit(r)">
            <div class="rule-name">{{ r.name }}</div>
            <div class="dim mono small-info">{{ summary(r) }}</div>
          </div>
          <button class="small" title="nach oben" :disabled="i === 0" @click="move(i, -1)">↑</button>
          <button class="small" title="nach unten" :disabled="i === state.rules.length - 1" @click="move(i, 1)">↓</button>
          <button class="small" title="bearbeiten" @click="edit(r)">✎</button>
          <button class="small" title="löschen" @click="remove(r)">🗑</button>
        </div>
        <div v-if="!state.rules.length" class="empty">Noch keine Regeln.</div>
      </div>
      <button v-if="!editing" @click="newRule">＋ Neue Regel</button>

      <fieldset v-if="editing">
        <legend>{{ editing.id ? "Regel bearbeiten" : "Neue Regel" }}</legend>
        <div class="field">
          <span>Name</span>
          <input v-model="editing.name" placeholder="z. B. Login langsam" />
        </div>
        <div class="field">
          <span>Aktion</span>
          <div class="chips">
            <label v-for="a in ACTIONS" :key="a.value" class="chip" :class="{ on: editing.action === a.value }">
              <input type="radio" :checked="editing.action === a.value" @change="setAction(a.value)" />{{ a.label }}
            </label>
          </div>
          <small>{{ actionInfo?.hint }}</small>
        </div>
        <div class="field">
          <span>URL-Muster</span>
          <input v-model="editing.pattern" placeholder="leer = alle · /api/login · *.example.com/api/* · re:^https://…" />
        </div>
        <div class="field">
          <span>Methoden (keine = alle)</span>
          <div class="chips">
            <label v-for="m in METHODS" :key="m" class="chip" :class="{ on: editing.methods.includes(m) }">
              <input type="checkbox" :checked="editing.methods.includes(m)" @change="toggleMethod(m)" />{{ m }}
            </label>
          </div>
        </div>

        <template v-if="editing.action === 'intercept'">
          <div class="field inline">
            <span>Was anhalten</span>
            <select v-model="editing.phase">
              <option value="request">Request (bevor er zum Server geht)</option>
              <option value="response">Response (bevor sie zum Browser geht)</option>
            </select>
          </div>
        </template>
        <template v-else-if="editing.action === 'respond'">
          <div class="field inline"><span>Status</span><input v-model.number="editing.params.status" type="number" min="100" max="599" /></div>
          <div class="field"><span>Header (eine Zeile pro Header)</span><textarea v-model="editing.params.headers" rows="2" /></div>
          <div class="field"><span>Body</span><textarea v-model="editing.params.body" rows="5" /></div>
        </template>
        <template v-else-if="editing.action === 'delay'">
          <div class="field inline">
            <span>Was verzögern</span>
            <select v-model="editing.phase">
              <option value="request">Request (vor dem Weiterleiten)</option>
              <option value="response">Response (vor dem Ausliefern)</option>
            </select>
          </div>
          <div class="field inline"><span>Verzögerung (ms)</span><input v-model.number="editing.params.ms" type="number" min="0" /></div>
          <div class="field inline"><span>+ zufällig bis (ms)</span><input v-model.number="editing.params.jitter_ms" type="number" min="0" /></div>
        </template>
        <template v-else-if="editing.action === 'bandwidth'">
          <div class="field inline">
            <span>Richtung</span>
            <select v-model="editing.phase">
              <option value="response">Download (Response)</option>
              <option value="request">Upload (Request)</option>
            </select>
          </div>
          <div class="field inline"><span>Rate (KB/s)</span><input v-model.number="editing.params.kbs" type="number" min="1" /></div>
        </template>
        <template v-else-if="editing.action === 'fail'">
          <div class="field inline"><span>Anteil (%)</span><input v-model.number="editing.params.percent" type="number" min="0" max="100" /></div>
          <div class="field inline">
            <span>Art</span>
            <select v-model="editing.params.mode">
              <option value="kill">Verbindung trennen</option>
              <option value="status">HTTP-Status</option>
            </select>
          </div>
          <div v-if="editing.params.mode === 'status'" class="field inline">
            <span>Status</span><input v-model.number="editing.params.status" type="number" min="100" max="599" />
          </div>
        </template>
        <template v-else-if="editing.action === 'drop_response'">
          <div class="field inline"><span>Anteil (%)</span><input v-model.number="editing.params.percent" type="number" min="0" max="100" /></div>
          <div class="field inline">
            <span>Art</span>
            <select v-model="editing.params.mode">
              <option value="kill">sofort trennen (Verbindungsfehler)</option>
              <option value="hang">hängen lassen (keine Antwort, Timeout)</option>
            </select>
          </div>
          <div v-if="editing.params.mode === 'hang'" class="field inline">
            <span>Danach trennen nach (s)</span><input v-model.number="editing.params.hang_s" type="number" min="1" />
          </div>
        </template>
        <template v-else-if="editing.action === 'truncate'">
          <div class="field inline">
            <span>Kürzen</span>
            <select v-model="editing.params.mode">
              <option value="percent">auf Prozent der Länge</option>
              <option value="bytes">nach Bytes</option>
            </select>
            <input v-model.number="editing.params.value" type="number" min="0" />
          </div>
        </template>

        <div class="modal-actions">
          <button @click="editing = null">Abbrechen</button>
          <button class="primary" @click="save">Speichern</button>
        </div>
      </fieldset>

      <div class="modal-actions">
        <button @click="state.showRules = false">Schließen</button>
      </div>
    </div>
  </div>
</template>

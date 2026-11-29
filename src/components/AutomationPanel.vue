<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { api, apiBase } from "../api";
import { askConfirm, askText, run, state, toast, viewSession } from "../state";
import type { RunConfig, Step, StepAction, TestRun, TestScript } from "../types";
import { fmtDateTime } from "../util/format";
import { saveBytes } from "../util/save";

const ACTIONS: { value: StepAction; label: string; element: boolean; valueLabel?: string }[] = [
  { value: "goto", label: "Seite öffnen", element: false, valueLabel: "URL" },
  { value: "click", label: "Klicken", element: true, valueLabel: "Anzahl" },
  { value: "type", label: "Eingeben", element: true, valueLabel: "Text" },
  { value: "select", label: "Auswahl (select)", element: true, valueLabel: "Wert" },
  { value: "press", label: "Taste", element: false, valueLabel: "z. B. Enter, ctrl+a" },
  { value: "clear", label: "Feld leeren", element: true },
  { value: "hover", label: "Hovern", element: true },
  { value: "wait", label: "Warten", element: false, valueLabel: "ms" },
  { value: "scroll", label: "Scrollen auf", element: false, valueLabel: "y (px)" },
  { value: "scroll_to", label: "Zu Element scrollen", element: true },
  { value: "assert", label: "Prüfen (Element/Text)", element: true, valueLabel: "enthält Text (optional)" },
  { value: "read", label: "Text lesen", element: true },
  { value: "read_attr", label: "Attribut lesen", element: true, valueLabel: "Attribut" },
  { value: "eval", label: "JavaScript", element: false, valueLabel: "Ausdruck" },
];
const actionInfo = (a: StepAction) => ACTIONS.find((x) => x.value === a)!;

const selectedId = ref<number | null>(state.automation.script_id ?? state.scripts[0]?.id ?? null);
const script = computed<TestScript | null>(() => state.scripts.find((s) => s.id === selectedId.value) ?? null);
const busy = computed(() => state.automation.mode !== "idle");
const recordingThis = computed(() => state.automation.mode === "recording" && state.automation.script_id === selectedId.value);
const runningThis = computed(() => state.automation.mode === "running" && state.automation.script_id === selectedId.value);

// ---------- local, editable copy of the steps ----------
const steps = ref<Step[]>([]);
const dirty = ref(false);
watch(
  () => [script.value?.id, script.value?.steps] as const,
  () => {
    if (!dirty.value || recordingThis.value) {
      steps.value = JSON.parse(JSON.stringify(script.value?.steps ?? []));
      dirty.value = false;
    }
  },
  { immediate: true, deep: true },
);
watch(selectedId, () => {
  dirty.value = false;
  steps.value = JSON.parse(JSON.stringify(script.value?.steps ?? []));
  loadRuns();
});

function getValue(s: Step): string {
  switch (s.action) {
    case "goto": return s.url ?? "";
    case "click": return String(s.count ?? 1);
    case "type": case "assert": return s.text ?? "";
    case "select": return s.value ?? "";
    case "press": return [...(s.mods ?? []), s.key ?? ""].join("+");
    case "wait": return String(s.ms ?? 0);
    case "scroll": return String(s.y ?? 0);
    case "read_attr": return s.attr ?? "";
    case "eval": return s.script ?? "";
    default: return "";
  }
}
function setValue(s: Step, v: string) {
  switch (s.action) {
    case "goto": s.url = v; break;
    case "click": s.count = Math.max(1, Number(v) || 1); break;
    case "type": case "assert": s.text = v; break;
    case "select": s.value = v; break;
    case "press": {
      const parts = v.split("+").map((p) => p.trim()).filter(Boolean);
      const mods = parts.slice(0, -1).map((m) => m.toLowerCase());
      s.key = parts[parts.length - 1] ?? "";
      s.mods = mods.filter((m) => ["ctrl", "alt", "shift", "meta"].includes(m));
      break;
    }
    case "wait": s.ms = Number(v) || 0; break;
    case "scroll": s.y = Number(v) || 0; break;
    case "read_attr": s.attr = v; break;
    case "eval": s.script = v; break;
  }
  dirty.value = true;
}
function setSelector(s: Step, v: string) {
  const rest = (s.selectors ?? []).slice(1).filter((x) => x !== v);
  s.selectors = v ? [v, ...rest] : rest;
  dirty.value = true;
}
function changeAction(s: Step, a: StepAction) {
  s.action = a;
  if (actionInfo(a).element && !s.selectors) s.selectors = [];
  dirty.value = true;
}
function move(i: number, d: number) {
  const j = i + d;
  if (j < 0 || j >= steps.value.length) return;
  [steps.value[i], steps.value[j]] = [steps.value[j], steps.value[i]];
  dirty.value = true;
}
function removeStep(i: number) {
  steps.value.splice(i, 1);
  dirty.value = true;
}
function addStep(after: number) {
  steps.value.splice(after + 1, 0, { action: "wait", ms: 1000 });
  dirty.value = true;
}
async function saveSteps() {
  if (!script.value) return;
  const r = await run(() => api.put<{ scripts: TestScript[] }>(`/api/automation/scripts/${script.value!.id}`, { steps: steps.value }));
  if (r) {
    state.scripts = r.scripts;
    dirty.value = false;
  }
}
function discard() {
  dirty.value = false;
  steps.value = JSON.parse(JSON.stringify(script.value?.steps ?? []));
}

// ---------- scripts ----------
async function newScript() {
  const name = await askText("Name des Tests", "Neuer Test");
  if (!name) return;
  const r = await run(() => api.post<{ scripts: TestScript[]; id: number }>("/api/automation/scripts", { name }));
  if (r) {
    state.scripts = r.scripts;
    selectedId.value = r.id;
  }
}
async function renameScript() {
  if (!script.value) return;
  const name = await askText("Name des Tests", script.value.name);
  if (!name || name === script.value.name) return;
  const r = await run(() => api.put<{ scripts: TestScript[] }>(`/api/automation/scripts/${script.value!.id}`, { name }));
  if (r) state.scripts = r.scripts;
}
async function deleteScript() {
  if (!script.value || !(await askConfirm(`Test „${script.value.name}“ samt Ergebnissen löschen?`))) return;
  const r = await run(() => api.del<{ scripts: TestScript[] }>(`/api/automation/scripts/${script.value!.id}`));
  if (r) {
    state.scripts = r.scripts;
    selectedId.value = r.scripts[0]?.id ?? null;
  }
}
const fileInput = ref<HTMLInputElement | null>(null);
async function importFile(e: Event) {
  const f = (e.target as HTMLInputElement).files?.[0];
  if (!f) return;
  await run(async () => {
    const data = JSON.parse(await f.text());
    const r = await api.post<{ scripts: TestScript[]; id: number }>("/api/automation/scripts", { import: data });
    state.scripts = r.scripts;
    selectedId.value = r.id;
  });
  (e.target as HTMLInputElement).value = "";
}

// ---------- record ----------
async function startRecording() {
  if (!script.value) return;
  if (dirty.value) await saveSteps();
  await run(() => api.post(`/api/automation/scripts/${script.value!.id}/record`));
}
async function stopRecording() {
  await run(() => api.post("/api/automation/record/stop"));
}

// ---------- replay ----------
const cfg = reactive<RunConfig>({ repeat: 1, pause_ms: 1000, step_delay_ms: 300, timeout_ms: 10000, stop_on_error: true, session_per_run: true });
watch(
  () => script.value?.id,
  () => Object.assign(cfg, { repeat: 1, pause_ms: 1000, step_delay_ms: 300, timeout_ms: 10000, stop_on_error: true, session_per_run: true }, script.value?.settings ?? {}),
  { immediate: true },
);
async function startRun() {
  if (!script.value) return;
  if (dirty.value) await saveSteps();
  await run(() => api.post(`/api/automation/scripts/${script.value!.id}/run`, cfg));
}
async function stopRun() {
  await run(() => api.post("/api/automation/stop"));
}

// ---------- results ----------
const runs = ref<TestRun[]>([]);
const openRun = ref<number | null>(null);
async function loadRuns() {
  if (!selectedId.value) {
    runs.value = [];
    return;
  }
  runs.value = (await run(() => api.get<{ runs: TestRun[] }>(`/api/automation/scripts/${selectedId.value}/runs`)))?.runs ?? [];
  if (runs.value[0] && openRun.value === null) openRun.value = runs.value[0].id;
}
loadRuns();
watch(() => state.runFinished, async () => {
  await loadRuns();
  openRun.value = runs.value[0]?.id ?? null;
});
watch(() => state.automation.progress?.step, () => {
  if (runningThis.value) loadRuns();
});
function runSummary(r: TestRun): string {
  const ok = r.results.filter((x) => x.ok).length;
  const label = { running: "läuft", ok: "OK", error: "Fehler", stopped: "gestoppt" }[r.status];
  return `${fmtDateTime(r.started * 1000)} · ${label} · ${ok}/${r.results.length} Läufe ok`;
}
function showSession(id: number | null) {
  if (id === null) return;
  viewSession(id);
  state.showAutomation = false;
}

// ---------- export ----------
async function exportScript(format: "selenium" | "toml" | "json") {
  if (!script.value) return;
  if (dirty.value) await saveSteps();
  await run(async () => {
    const r = await fetch(`${apiBase()}/api/automation/scripts/${script.value!.id}/export?format=${format}`);
    if (!r.ok) throw new Error(`Export fehlgeschlagen: HTTP ${r.status}`);
    const ext = { selenium: "py", toml: "toml", json: "json" }[format];
    const name = script.value!.name.replace(/[\\/:*?"<>|]+/g, "_").trim() || "test";
    const saved = await saveBytes(new Uint8Array(await r.arrayBuffer()), `${name}.${ext}`);
    if (saved) toast(`Gespeichert: ${saved}`);
  });
}

const isChromium = computed(() => state.settings?.browser.kind === "chromium");
const maximized = ref(false);
</script>

<template>
  <div class="modal-bg" @click.self="state.showAutomation = false">
    <div class="modal automation" :class="{ max: maximized }">
      <div class="ic-head">
        <h2>Test-Automation</h2>
        <span class="spacer" />
        <button @click="maximized = !maximized">{{ maximized ? "Verkleinern" : "Maximieren" }}</button>
        <button @click="state.showAutomation = false">Schließen</button>
      </div>
      <div class="au-disclaimer">
        ⚠ Nur zum Testen eigener oder freigegebener Seiten. Vorher die Erlaubnis des Seitenbetreibers einholen.
        Abgespielt wird mit festen Pausen, ohne Nachahmung menschlichen Verhaltens.
      </div>
      <div v-if="!isChromium" class="au-warn">Aufnahme und Abspielen gehen nur mit Chromium/Chrome/Edge (Einstellungen → Browser).</div>
      <div v-if="state.automation.error" class="au-warn">{{ state.automation.error }}</div>

      <div class="au-body">
        <div class="au-list">
          <div v-for="s in state.scripts" :key="s.id" class="ic-item" :class="{ sel: s.id === selectedId }" @click="selectedId = s.id">
            <div><b>{{ s.name }}</b></div>
            <div class="dim small-info">{{ s.steps.length }} Schritte · {{ fmtDateTime(s.updated * 1000) }}</div>
          </div>
          <div v-if="!state.scripts.length" class="empty">Noch keine Tests.</div>
          <button :disabled="busy" @click="newScript">＋ Neuer Test</button>
          <button :disabled="busy" @click="fileInput?.click()">JSON importieren</button>
          <input ref="fileInput" type="file" accept=".json,application/json" hidden @change="importFile" />
        </div>

        <div v-if="script" class="au-main">
          <div class="au-bar">
            <h3>{{ script.name }}</h3>
            <button class="small" :disabled="busy" title="Umbenennen" @click="renameScript">✎</button>
            <button class="small" :disabled="busy" title="Test löschen" @click="deleteScript">🗑</button>
            <span class="spacer" />
            <button v-if="!recordingThis" :disabled="busy || !isChromium" class="rec"
              title="Aktionen im aktiven Tab des Testbrowsers aufnehmen (wird an die Schritte angehängt)" @click="startRecording">● Aufnahme starten</button>
            <button v-else class="rec on" @click="stopRecording">■ Aufnahme stoppen</button>
          </div>
          <div v-if="recordingThis" class="au-hint">
            Aufnahme läuft: im Testbrowser klicken, tippen, Tasten drücken. Schritte erscheinen hier live.
          </div>

          <div class="au-steps">
            <div class="au-step head"><span>#</span><span>Aktion</span><span>Ziel (Selektor)</span><span>Wert</span><span /></div>
            <div v-for="(s, i) in steps" :key="i" class="au-step"
              :class="{ cur: runningThis && state.automation.progress?.step === i + 1 }">
              <span class="dim">{{ i + 1 }}</span>
              <select :value="s.action" :disabled="recordingThis" @change="changeAction(s, ($event.target as HTMLSelectElement).value as StepAction)">
                <option v-for="a in ACTIONS" :key="a.value" :value="a.value">{{ a.label }}</option>
              </select>
              <input v-if="actionInfo(s.action).element" class="mono" :value="s.selectors?.[0] ?? ''" :disabled="recordingThis"
                :title="(s.label ? 'Gesehen: ' + s.label + '\n' : '') + (s.selectors?.length ? 'Selektoren (Reihenfolge = Fallbacks):\n' + s.selectors.join('\n') : '')"
                placeholder="#id, .klasse, //xpath" @change="setSelector(s, ($event.target as HTMLInputElement).value)" />
              <span v-else />
              <input v-if="actionInfo(s.action).valueLabel" :type="s.secret ? 'password' : 'text'" :value="getValue(s)"
                :placeholder="actionInfo(s.action).valueLabel" :disabled="recordingThis" class="mono"
                @change="setValue(s, ($event.target as HTMLInputElement).value)" />
              <span v-else />
              <span class="au-btns">
                <button class="small" title="nach oben" :disabled="recordingThis || i === 0" @click="move(i, -1)">↑</button>
                <button class="small" title="nach unten" :disabled="recordingThis || i === steps.length - 1" @click="move(i, 1)">↓</button>
                <button class="small" title="Schritt darunter einfügen" :disabled="recordingThis" @click="addStep(i)">＋</button>
                <button class="small" title="löschen" :disabled="recordingThis" @click="removeStep(i)">✕</button>
              </span>
            </div>
            <div v-if="!steps.length" class="empty">
              Noch keine Schritte. Testbrowser über „Browser starten“ öffnen, Seite aufrufen, dann „Aufnahme starten“.
            </div>
          </div>
          <div class="au-bar">
            <button class="small" :disabled="recordingThis" @click="addStep(steps.length - 1)">＋ Schritt</button>
            <span class="spacer" />
            <template v-if="dirty">
              <span class="badge warn">ungespeichert</span>
              <button class="small" @click="discard">Verwerfen</button>
              <button class="small primary" @click="saveSteps">Speichern</button>
            </template>
          </div>

          <fieldset>
            <legend>Abspielen</legend>
            <div class="au-cfg">
              <label>Wiederholungen <input v-model.number="cfg.repeat" type="number" min="1" /></label>
              <label>Pause zwischen Läufen (ms) <input v-model.number="cfg.pause_ms" type="number" min="0" /></label>
              <label>Pause zwischen Schritten (ms) <input v-model.number="cfg.step_delay_ms" type="number" min="0" /></label>
              <label>Timeout je Schritt (ms) <input v-model.number="cfg.timeout_ms" type="number" min="500" /></label>
            </div>
            <label class="check"><input v-model="cfg.stop_on_error" type="checkbox" /> Bei Fehler abbrechen (sonst nächster Schritt)</label>
            <label class="check"><input v-model="cfg.session_per_run" type="checkbox" /> Jeder Lauf in eigener Session (Requests pro Lauf vergleichbar)</label>
            <div class="au-bar">
              <button v-if="!runningThis" class="primary" :disabled="busy || !steps.length || !isChromium" @click="startRun">▶ Abspielen</button>
              <button v-else @click="stopRun">■ Stopp</button>
              <span v-if="runningThis && state.automation.progress" class="dim">
                Lauf {{ state.automation.progress.run }}/{{ state.automation.progress.runs }} ·
                Schritt {{ state.automation.progress.step }}/{{ state.automation.progress.steps }}
              </span>
              <span class="spacer" />
              <span class="dim small-info">Export:</span>
              <button class="small" title="Python-Skript für Selenium WebDriver" @click="exportScript('selenium')">Selenium (.py)</button>
              <button class="small" title="Format von workname1" @click="exportScript('toml')">TOML</button>
              <button class="small" title="PostScope-Test, wieder importierbar" @click="exportScript('json')">JSON</button>
            </div>
          </fieldset>

          <fieldset v-if="runs.length">
            <legend>Ergebnisse</legend>
            <div v-for="r in runs" :key="r.id" class="au-run">
              <div class="au-run-head" :class="r.status" @click="openRun = openRun === r.id ? null : r.id">
                {{ openRun === r.id ? "▾" : "▸" }} {{ runSummary(r) }}
              </div>
              <div v-if="openRun === r.id">
                <div v-for="res in r.results" :key="res.run" class="au-res">
                  <div>
                    <b :class="res.ok ? 'st-ok' : 'st-err'">Lauf {{ res.run }} {{ res.ok ? "✓" : "✗" }}</b>
                    <a v-if="res.session_id" class="link" @click="showSession(res.session_id)"> Requests dieses Laufs ansehen</a>
                  </div>
                  <div v-for="st in res.steps" :key="st.i" class="au-res-step" :class="{ err: !st.ok }">
                    <span class="dim">{{ st.i }}</span>
                    <span class="mono">{{ st.what }}</span>
                    <span class="dim">{{ st.ms }} ms</span>
                    <span v-if="st.error" class="st-err">{{ st.error }}</span>
                    <span v-else-if="st.value !== null && st.value !== undefined" class="mono">= {{ JSON.stringify(st.value) }}</span>
                    <img v-if="st.screenshot" class="thumb" :src="'data:image/jpeg;base64,' + st.screenshot"
                      title="Screenshot beim Fehler" @click="state.lightbox = 'data:image/jpeg;base64,' + st.screenshot" />
                  </div>
                </div>
              </div>
            </div>
          </fieldset>
        </div>
        <div v-else class="empty big">Test auswählen oder neu anlegen.</div>
      </div>
    </div>
  </div>
</template>

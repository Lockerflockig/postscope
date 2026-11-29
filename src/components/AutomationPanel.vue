<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { api, apiBase } from "../api";
import { t } from "../i18n";
import { askConfirm, askText, run, state, toast, viewSession } from "../state";
import type { RunConfig, Step, StepAction, TestRun, TestScript } from "../types";
import { fmtDateTime } from "../util/format";
import { saveBytes } from "../util/save";

const ACTIONS: { value: StepAction; label: string; element: boolean; valueLabel?: string }[] = [
  { value: "goto", label: "Open page", element: false, valueLabel: "URL" },
  { value: "click", label: "Click", element: true, valueLabel: "Count" },
  { value: "type", label: "Type text", element: true, valueLabel: "Text" },
  { value: "select", label: "Choose (select)", element: true, valueLabel: "Value" },
  { value: "press", label: "Key", element: false, valueLabel: "e.g. Enter, ctrl+a" },
  { value: "clear", label: "Clear field", element: true },
  { value: "hover", label: "Hover", element: true },
  { value: "wait", label: "Wait", element: false, valueLabel: "ms" },
  { value: "scroll", label: "Scroll to", element: false, valueLabel: "y (px)" },
  { value: "scroll_to", label: "Scroll to element", element: true },
  { value: "assert", label: "Check (element/text)", element: true, valueLabel: "contains text (optional)" },
  { value: "read", label: "Read text", element: true },
  { value: "read_attr", label: "Read attribute", element: true, valueLabel: "Attribute" },
  { value: "eval", label: "JavaScript", element: false, valueLabel: "Expression" },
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
  const name = await askText(t("Test name"), t("New test"));
  if (!name) return;
  const r = await run(() => api.post<{ scripts: TestScript[]; id: number }>("/api/automation/scripts", { name }));
  if (r) {
    state.scripts = r.scripts;
    selectedId.value = r.id;
  }
}
async function renameScript() {
  if (!script.value) return;
  const name = await askText(t("Test name"), script.value.name);
  if (!name || name === script.value.name) return;
  const r = await run(() => api.put<{ scripts: TestScript[] }>(`/api/automation/scripts/${script.value!.id}`, { name }));
  if (r) state.scripts = r.scripts;
}
async function deleteScript() {
  if (!script.value || !(await askConfirm(t("Delete test \"{name}\" including its results?", { name: script.value.name })))) return;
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
  const label = { running: t("running"), ok: "OK", error: t("error"), stopped: t("stopped") }[r.status];
  return `${fmtDateTime(r.started * 1000)} · ${label} · ${t("{ok}/{n} runs ok", { ok, n: r.results.length })}`;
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
    if (!r.ok) throw new Error(t("Export failed: HTTP {status}", { status: r.status }));
    const ext = { selenium: "py", toml: "toml", json: "json" }[format];
    const name = script.value!.name.replace(/[\\/:*?"<>|]+/g, "_").trim() || "test";
    const saved = await saveBytes(new Uint8Array(await r.arrayBuffer()), `${name}.${ext}`);
    if (saved) toast(t("Saved: {path}", { path: saved }));
  });
}

const isChromium = computed(() => state.settings?.browser.kind === "chromium");
const maximized = ref(false);
</script>

<template>
  <div class="modal-bg" @click.self="state.showAutomation = false">
    <div class="modal automation" :class="{ max: maximized }">
      <div class="ic-head">
        <h2>{{ t("Test automation") }}</h2>
        <span class="spacer" />
        <button @click="maximized = !maximized">{{ maximized ? t("Restore") : t("Maximize") }}</button>
        <button @click="state.showAutomation = false">{{ t("Close") }}</button>
      </div>
      <div class="au-disclaimer">
        ⚠ {{ t("Only for testing your own or permitted sites. Get the site operator's permission first. Replay uses fixed pauses, without imitating human behaviour.") }}
      </div>
      <div v-if="!isChromium" class="au-warn">{{ t("Recording and replay only work with Chromium/Chrome/Edge (Settings → Browser).") }}</div>
      <div v-if="state.automation.error" class="au-warn">{{ state.automation.error }}</div>

      <div class="au-body">
        <div class="au-list">
          <div v-for="s in state.scripts" :key="s.id" class="ic-item" :class="{ sel: s.id === selectedId }" @click="selectedId = s.id">
            <div><b>{{ s.name }}</b></div>
            <div class="dim small-info">{{ t("{n} steps", { n: s.steps.length }) }} · {{ fmtDateTime(s.updated * 1000) }}</div>
          </div>
          <div v-if="!state.scripts.length" class="empty">{{ t("No tests yet.") }}</div>
          <button :disabled="busy" @click="newScript">＋ {{ t("New test") }}</button>
          <button :disabled="busy" @click="fileInput?.click()">{{ t("Import JSON") }}</button>
          <input ref="fileInput" type="file" accept=".json,application/json" hidden @change="importFile" />
        </div>

        <div v-if="script" class="au-main">
          <div class="au-bar">
            <h3>{{ script.name }}</h3>
            <button class="small" :disabled="busy" :title="t('Rename')" @click="renameScript">✎</button>
            <button class="small" :disabled="busy" :title="t('Delete test')" @click="deleteScript">🗑</button>
            <span class="spacer" />
            <button v-if="!recordingThis" :disabled="busy || !isChromium" class="rec"
              :title="t('Record actions in the active tab of the test browser (appended to the steps)')" @click="startRecording">● {{ t("Start recording") }}</button>
            <button v-else class="rec on" @click="stopRecording">■ {{ t("Stop recording") }}</button>
          </div>
          <div v-if="recordingThis" class="au-hint">
            {{ t("Recording: click, type and press keys in the test browser. Steps appear here live.") }}
          </div>

          <div class="au-steps">
            <div class="au-step head"><span>#</span><span>{{ t("Action") }}</span><span>{{ t("Target (selector)") }}</span><span>{{ t("Value") }}</span><span /></div>
            <div v-for="(s, i) in steps" :key="i" class="au-step"
              :class="{ cur: runningThis && state.automation.progress?.step === i + 1 }">
              <span class="dim">{{ i + 1 }}</span>
              <select :value="s.action" :disabled="recordingThis" @change="changeAction(s, ($event.target as HTMLSelectElement).value as StepAction)">
                <option v-for="a in ACTIONS" :key="a.value" :value="a.value">{{ t(a.label) }}</option>
              </select>
              <input v-if="actionInfo(s.action).element" class="mono" :value="s.selectors?.[0] ?? ''" :disabled="recordingThis"
                :title="(s.label ? t('Seen: {label}', { label: s.label }) + '\n' : '') + (s.selectors?.length ? t('Selectors (order = fallbacks):') + '\n' + s.selectors.join('\n') : '')"
                placeholder="#id, .klasse, //xpath" @change="setSelector(s, ($event.target as HTMLInputElement).value)" />
              <span v-else />
              <input v-if="actionInfo(s.action).valueLabel" :type="s.secret ? 'password' : 'text'" :value="getValue(s)"
                :placeholder="t(actionInfo(s.action).valueLabel ?? '')" :disabled="recordingThis" class="mono"
                @change="setValue(s, ($event.target as HTMLInputElement).value)" />
              <span v-else />
              <span class="au-btns">
                <button class="small" :title="t('up')" :disabled="recordingThis || i === 0" @click="move(i, -1)">↑</button>
                <button class="small" :title="t('down')" :disabled="recordingThis || i === steps.length - 1" @click="move(i, 1)">↓</button>
                <button class="small" :title="t('Insert a step below')" :disabled="recordingThis" @click="addStep(i)">＋</button>
                <button class="small" :title="t('delete')" :disabled="recordingThis" @click="removeStep(i)">✕</button>
              </span>
            </div>
            <div v-if="!steps.length" class="empty">
              {{ t("No steps yet. Open the test browser with \"Launch browser\", open the page, then \"Start recording\".") }}
            </div>
          </div>
          <div class="au-bar">
            <button class="small" :disabled="recordingThis" @click="addStep(steps.length - 1)">＋ {{ t("Step") }}</button>
            <span class="spacer" />
            <template v-if="dirty">
              <span class="badge warn">{{ t("unsaved") }}</span>
              <button class="small" @click="discard">{{ t("Discard") }}</button>
              <button class="small primary" @click="saveSteps">{{ t("Save") }}</button>
            </template>
          </div>

          <fieldset>
            <legend>{{ t("Replay") }}</legend>
            <div class="au-cfg">
              <label>{{ t("Repeats") }} <input v-model.number="cfg.repeat" type="number" min="1" /></label>
              <label>{{ t("Pause between runs (ms)") }} <input v-model.number="cfg.pause_ms" type="number" min="0" /></label>
              <label>{{ t("Pause between steps (ms)") }} <input v-model.number="cfg.step_delay_ms" type="number" min="0" /></label>
              <label>{{ t("Timeout per step (ms)") }} <input v-model.number="cfg.timeout_ms" type="number" min="500" /></label>
            </div>
            <label class="check"><input v-model="cfg.stop_on_error" type="checkbox" /> {{ t("Stop on error (otherwise next step)") }}</label>
            <label class="check"><input v-model="cfg.session_per_run" type="checkbox" /> {{ t("Each run in its own session (requests comparable per run)") }}</label>
            <div class="au-bar">
              <button v-if="!runningThis" class="primary" :disabled="busy || !steps.length || !isChromium" @click="startRun">▶ {{ t("Play") }}</button>
              <button v-else @click="stopRun">■ {{ t("Stop") }}</button>
              <span v-if="runningThis && state.automation.progress" class="dim">
                {{ t("Run {r}/{rs} · step {s}/{ss}", { r: state.automation.progress.run, rs: state.automation.progress.runs, s: state.automation.progress.step, ss: state.automation.progress.steps }) }}
              </span>
              <span class="spacer" />
              <span class="dim small-info">Export:</span>
              <button class="small" :title="t('Python script for Selenium WebDriver')" @click="exportScript('selenium')">Selenium (.py)</button>
              <button class="small" :title="t('workname1 format')" @click="exportScript('toml')">TOML</button>
              <button class="small" :title="t('PostScope test, can be imported again')" @click="exportScript('json')">JSON</button>
            </div>
          </fieldset>

          <fieldset v-if="runs.length">
            <legend>{{ t("Results") }}</legend>
            <div v-for="r in runs" :key="r.id" class="au-run">
              <div class="au-run-head" :class="r.status" @click="openRun = openRun === r.id ? null : r.id">
                {{ openRun === r.id ? "▾" : "▸" }} {{ runSummary(r) }}
              </div>
              <div v-if="openRun === r.id">
                <div v-for="res in r.results" :key="res.run" class="au-res">
                  <div>
                    <b :class="res.ok ? 'st-ok' : 'st-err'">{{ t("Run {n}", { n: res.run }) }} {{ res.ok ? "✓" : "✗" }}</b>
                    <a v-if="res.session_id" class="link" @click="showSession(res.session_id)"> {{ t("Show the requests of this run") }}</a>
                  </div>
                  <div v-for="st in res.steps" :key="st.i" class="au-res-step" :class="{ err: !st.ok }">
                    <span class="dim">{{ st.i }}</span>
                    <span class="mono">{{ st.what }}</span>
                    <span class="dim">{{ st.ms }} ms</span>
                    <span v-if="st.error" class="st-err">{{ st.error }}</span>
                    <span v-else-if="st.value !== null && st.value !== undefined" class="mono">= {{ JSON.stringify(st.value) }}</span>
                    <img v-if="st.screenshot" class="thumb" :src="'data:image/jpeg;base64,' + st.screenshot"
                      :title="t('Screenshot at the error')" @click="state.lightbox = 'data:image/jpeg;base64,' + st.screenshot" />
                  </div>
                </div>
              </div>
            </div>
          </fieldset>
        </div>
        <div v-else class="empty big">{{ t("Select a test or create a new one.") }}</div>
      </div>
    </div>
  </div>
</template>

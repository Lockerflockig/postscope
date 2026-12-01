<script setup lang="ts">
import { computed, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run, state, toast } from "../state";
import type { SequenceStatus } from "../types";

interface Pending {
  name: string;
  scenario: unknown;
}

const seq = computed(() => state.sequence);
const pending = ref<Pending[]>([]); // files picked but not loaded into the core yet
const useSettings = ref(state.sequence.use_settings);
const autoOn = ref(false);
const scriptId = ref<number | null>(state.scripts[0]?.id ?? null);
const waitS = ref(20);
const fileInput = ref<HTMLInputElement | null>(null);
const busy = ref(false);

// the list shown: what's loaded in the core, or the freshly picked files
const list = computed(() => (pending.value.length ? pending.value.map((p) => ({ name: p.name, note: "" })) : seq.value.items));
const dirty = computed(() => pending.value.length > 0);

async function pickFiles(e: Event) {
  const input = e.target as HTMLInputElement;
  const files = [...(input.files ?? [])].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));
  input.value = "";
  const add: Pending[] = [];
  for (const f of files) {
    try {
      add.push({ name: f.name.replace(/\.postscope\.json$|\.json$/i, ""), scenario: JSON.parse(await f.text()) });
    } catch {
      toast(t("Not a PostScope scenario file") + `: ${f.name}`, "error");
    }
  }
  const base = pending.value.length ? pending.value : [];
  pending.value = [...base, ...add];
}

function move(i: number, d: number) {
  const j = i + d;
  if (j < 0 || j >= pending.value.length) return;
  const a = pending.value;
  [a[i], a[j]] = [a[j], a[i]];
}

async function load(): Promise<boolean> {
  if (!dirty.value) return true;
  const r = await run(() => api.put<SequenceStatus>("/api/sequence", { items: pending.value, use_settings: useSettings.value }));
  if (r) {
    state.sequence = r;
    pending.value = [];
  }
  return !!r;
}

async function start(index = 0) {
  busy.value = true;
  if (await load()) {
    const auto = autoOn.value && scriptId.value ? { script_id: scriptId.value, wait_s: waitS.value } : null;
    const r = await run(() => api.post<SequenceStatus>("/api/sequence/start", { index, auto, use_settings: useSettings.value }));
    if (r) {
      state.sequence = r;
      state.showScenario = false;
    }
  }
  busy.value = false;
}

async function stop() {
  const r = await run(() => api.post<SequenceStatus>("/api/sequence/stop", {}));
  if (r) state.sequence = r;
}
</script>

<template>
  <div class="seq">
    <p class="dim">{{ t("Play several scenarios one after another. Each one replaces the rules, switches the packet simulation and records into its own session; stopping restores your rules and session.") }}</p>

    <div class="row-inline">
      <button :disabled="seq.running" @click="fileInput?.click()">{{ t("Add scenario files …") }}</button>
      <button v-if="dirty" class="small" @click="pending = []">{{ t("Discard") }}</button>
      <input ref="fileInput" type="file" accept=".json,application/json" multiple hidden @change="pickFiles" />
    </div>

    <ol v-if="list.length" class="seq-list">
      <li v-for="(it, i) in list" :key="i" :class="{ cur: seq.running && seq.index === i }">
        <span class="seq-name">{{ it.name }}</span>
        <span v-if="!dirty && seq.items[i]" class="dim small-info">
          {{ t("{n} rules", { n: seq.items[i].rules }) }}<template v-if="seq.items[i].netsim"> · {{ t("packet sim") }}</template>
        </span>
        <span v-if="seq.notes[String(i)]?.length" class="st-err small-info" :title="seq.notes[String(i)].join('\n')">⚠ {{ seq.notes[String(i)].length }}</span>
        <span class="spacer" />
        <template v-if="dirty">
          <button class="small" @click="move(i, -1)">↑</button>
          <button class="small" @click="move(i, 1)">↓</button>
          <button class="small" @click="pending.splice(i, 1)">✕</button>
        </template>
        <button v-else-if="!seq.running" class="small" :disabled="busy" @click="start(i)">▶ {{ t("from here") }}</button>
      </li>
    </ol>
    <div v-else class="empty">{{ t("No scenarios loaded") }}</div>

    <fieldset>
      <legend>{{ t("Options") }}</legend>
      <label class="check"><input v-model="useSettings" type="checkbox" :disabled="seq.running" />
        {{ t("Also apply the settings stored in the files") }}</label>
      <label class="check"><input v-model="autoOn" type="checkbox" :disabled="seq.running || !state.scripts.length" />
        {{ t("Automatic: per scenario run a test script once, then wait and continue") }}</label>
      <div v-if="autoOn" class="row-inline seq-auto">
        <select v-model="scriptId">
          <option v-for="s in state.scripts" :key="s.id" :value="s.id">{{ s.name }}</option>
        </select>
        <label class="field inline"><span>{{ t("then wait (s)") }}</span><input v-model.number="waitS" type="number" min="0" /></label>
      </div>
      <small v-if="autoOn" class="dim">{{ t("Wait at least as long as the dead zone plus the app's retries. Needs the test browser started via PostScope.") }}</small>
      <small v-if="!state.scripts.length" class="dim">{{ t("For the automatic mode record the sale once under Automation.") }}</small>
    </fieldset>

    <div v-if="seq.error" class="au-warn">{{ seq.error }}</div>

    <div class="modal-actions">
      <button @click="state.showScenario = false">{{ t("Close") }}</button>
      <button v-if="seq.running" class="primary" @click="stop">■ {{ t("Stop sequence") }}</button>
      <button v-else class="primary" :disabled="busy || !list.length" @click="start(0)">▶ {{ t("Start sequence") }}</button>
    </div>
  </div>
</template>

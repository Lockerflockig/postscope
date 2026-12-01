<script setup lang="ts">
import { computed, reactive, ref } from "vue";
import { api } from "../api";
import { t } from "../i18n";
import { run, state, toast } from "../state";
import { saveBytes } from "../util/save";
import SequencePanel from "./SequencePanel.vue";

type Part = "rules" | "settings" | "netsim" | "throttle" | "tests";
const PART_LABELS: Record<Part, string> = {
  rules: "Rules",
  settings: "Settings (filters, repeat detection, masking, language …)",
  netsim: "Packet simulation profile",
  throttle: "Browser throttling",
  tests: "Test scripts",
};
const PARTS = Object.keys(PART_LABELS) as Part[];

interface Preview {
  name: string;
  note: string;
  created: string;
  app_version: string;
  rules: { name: string; action: string; pattern: string; enabled: boolean; methods: string[]; max_hits: number }[] | null;
  settings: string[] | null;
  netsim: Record<string, unknown> | null;
  throttle: string | null;
  tests: string[] | null;
  problems: string[];
}

const tab = computed({ get: () => state.scenarioTab, set: (v) => (state.scenarioTab = v) });
const busy = ref(false);

// ---------- export ----------
const name = ref(t("Scenario"));
const note = ref("");
const netsimProfile = computed(() => state.netsim.profile ?? state.netsim.draft ?? null);
const exportParts = reactive<Record<Part, boolean>>({ rules: true, settings: true, netsim: true, throttle: false, tests: false });
const exportInfo = computed<Record<Part, string>>(() => ({
  rules: t("{n} rules", { n: state.rules.length }),
  settings: t("without ports, browser path and profile folder"),
  netsim: netsimProfile.value ? t("last used profile") : t("none used yet"),
  throttle: state.throttle.preset,
  tests: t("{n} tests", { n: state.scripts.length }),
}));

async function doExport() {
  busy.value = true;
  await run(async () => {
    const parts = PARTS.filter((p) => exportParts[p]);
    const bytes = await api.postBytes("/api/scenario/export", { name: name.value, note: note.value, parts });
    const file = (name.value.trim() || "scenario").replace(/[\\/:*?"<>|]+/g, "_") + ".postscope.json";
    const saved = await saveBytes(bytes, file, "application/json");
    toast(saved ? t("Saved: {path}", { path: saved }) : t("Scenario exported"));
  });
  busy.value = false;
}

// ---------- import ----------
const fileInput = ref<HTMLInputElement | null>(null);
const fileName = ref("");
const raw = ref<unknown>(null);
const preview = ref<Preview | null>(null);
const importParts = reactive<Record<Part, boolean>>({ rules: true, settings: false, netsim: true, throttle: false, tests: true });
const rulesMode = ref<"add" | "replace">("add");
const result = ref<{ done: string[]; notes: string[] } | null>(null);

const present = (p: Part) => {
  const v = preview.value;
  if (!v) return false;
  return p === "netsim" ? !!v.netsim : p === "throttle" ? !!v.throttle : v[p] !== null;
};

async function pickFile(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  preview.value = null;
  result.value = null;
  await run(async () => {
    let data: unknown;
    try {
      data = JSON.parse(await file.text());
    } catch {
      throw new Error(t("Not a PostScope scenario file"));
    }
    preview.value = await api.post<Preview>("/api/scenario/preview", { scenario: data });
    raw.value = data;
    fileName.value = file.name;
  });
}

const chosen = computed(() => PARTS.filter((p) => present(p) && importParts[p]));

async function doImport() {
  busy.value = true;
  const r = await run(() =>
    api.post<{ done: string[]; notes: string[] }>("/api/scenario/import", {
      scenario: raw.value,
      parts: chosen.value,
      rules_mode: rulesMode.value,
    }),
  );
  busy.value = false;
  if (r) {
    result.value = r;
    toast(t("Imported: {list}", { list: r.done.join(", ") || "–" }));
  }
}
</script>

<template>
  <div class="modal-bg" @click.self="state.showScenario = false">
    <div class="modal">
      <h2>{{ t("Scenario") }}</h2>
      <p class="dim">{{ t("A scenario file holds rules, settings and simulation profiles, to reuse a test setup or move it to another machine.") }}</p>
      <nav class="tabs">
        <button :class="{ on: tab === 'export' }" @click="tab = 'export'">{{ t("Export") }}</button>
        <button :class="{ on: tab === 'import' }" @click="tab = 'import'">{{ t("Import") }}</button>
        <button :class="{ on: tab === 'sequence' }" @click="tab = 'sequence'">{{ t("Sequence") }}<template v-if="state.sequence.running"> ▶</template></button>
      </nav>

      <SequencePanel v-if="tab === 'sequence'" />
      <template v-else-if="tab === 'export'">
        <fieldset>
          <legend>{{ t("Content") }}</legend>
          <label v-for="p in PARTS" :key="p" class="check">
            <input v-model="exportParts[p]" type="checkbox" :disabled="p === 'netsim' && !netsimProfile" />
            {{ t(PART_LABELS[p]) }} <span class="dim">({{ exportInfo[p] }})</span>
          </label>
        </fieldset>
        <fieldset>
          <legend>{{ t("Description") }}</legend>
          <div class="field"><span>{{ t("Name") }}</span><input v-model="name" /></div>
          <div class="field"><span>{{ t("Note (what this scenario reproduces)") }}</span><textarea v-model="note" rows="3" /></div>
        </fieldset>
        <div class="modal-actions">
          <button @click="state.showScenario = false">{{ t("Close") }}</button>
          <button class="primary" :disabled="busy || !PARTS.some((p) => exportParts[p])" @click="doExport">{{ t("Export scenario") }}</button>
        </div>
      </template>

      <template v-else>
        <div class="row-inline">
          <button @click="fileInput?.click()">{{ t("Choose file …") }}</button>
          <span class="dim">{{ fileName }}</span>
          <input ref="fileInput" type="file" accept=".json,application/json" hidden @change="pickFile" />
        </div>
        <template v-if="preview">
          <fieldset>
            <legend>{{ preview.name || fileName }}</legend>
            <p v-if="preview.note" class="sc-note">{{ preview.note }}</p>
            <small class="dim">{{ preview.created }}<template v-if="preview.app_version"> · PostScope {{ preview.app_version }}</template></small>
            <div v-for="p in PARTS" :key="p" class="sc-part" :class="{ off: !present(p) }">
              <label class="check">
                <input v-model="importParts[p]" type="checkbox" :disabled="!present(p)" />
                {{ t(PART_LABELS[p]) }}
                <span v-if="!present(p)" class="dim">– {{ t("not in the file") }}</span>
                <span v-else-if="p === 'throttle'" class="dim">({{ preview.throttle }})</span>
                <span v-else-if="p === 'netsim'" class="dim">({{ t("loaded into the dialog, not started") }})</span>
                <span v-else-if="p === 'settings'" class="dim">({{ preview.settings?.join(", ") }})</span>
              </label>
              <ul v-if="p === 'rules' && present(p) && preview.rules?.length" class="sc-list">
                <li v-for="(r, i) in preview.rules" :key="i" :class="{ dim: !r.enabled }">
                  <b>{{ r.name }}</b> · {{ r.action }}<template v-if="r.methods.length"> · {{ r.methods.join(",") }}</template>
                  <template v-if="r.pattern"> · <span class="mono">{{ r.pattern }}</span></template>
                  <template v-if="r.max_hits"> · {{ t("max. {n}×", { n: r.max_hits }) }}</template>
                  <template v-if="!r.enabled"> · {{ t("off") }}</template>
                </li>
              </ul>
              <div v-if="p === 'rules' && present(p) && importParts.rules" class="row-inline sc-mode">
                <label class="check"><input v-model="rulesMode" type="radio" value="add" /> {{ t("Add (same name = replace)") }}</label>
                <label class="check"><input v-model="rulesMode" type="radio" value="replace" /> {{ t("Replace all current rules") }}</label>
              </div>
              <ul v-if="p === 'tests' && present(p) && preview.tests?.length" class="sc-list">
                <li v-for="(n, i) in preview.tests" :key="i">{{ n }}</li>
              </ul>
            </div>
          </fieldset>
          <div v-if="preview.problems.length" class="au-warn">
            <div v-for="(m, i) in preview.problems" :key="i">{{ m }}</div>
          </div>
        </template>
        <div v-if="result" class="sc-result">
          <div>✓ {{ result.done.join(", ") || "–" }}</div>
          <div v-for="(n, i) in result.notes" :key="i" class="dim">{{ n }}</div>
        </div>
        <div class="modal-actions">
          <button @click="state.showScenario = false">{{ t("Close") }}</button>
          <button class="primary" :disabled="busy || !preview || !chosen.length" @click="doImport">{{ t("Import") }}</button>
        </div>
      </template>
    </div>
  </div>
</template>
